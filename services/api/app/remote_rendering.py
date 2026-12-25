"""Run the editor's render jobs on the private remote renderer (MANIM_STUDIO_RENDER_QUEUE=remote).

Each local job keeps its record, scene snapshot and log on this machine. A supervising thread submits the saved scene to
the renderer with an Idempotency-Key derived from the local job ID, so a restart or a lost answer never starts a second
render. It mirrors the renderer's queue position and stages, forwards cancellation, then downloads the MP4 and accepts it
only when its size and SHA-256 match the renderer's manifest and the manifest's identity matches the scene this editor
compiled. The verified MP4 and manifest are published into local render history like a local render. Nothing here
starts Manim or decodes video on this machine.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import update

from .audio_policy import AUDIO_RENDER_UNAVAILABLE, recorded_audio_blocked
from .config import get_settings
from .db import session_scope
from .models import RenderJobRecord
from .remote_renderer import RemoteRenderer, RendererRejected, RendererUnavailable
from .render_identity import ArtifactManifest, RendererProvenance, verify_profile
from .rendering.events import notify_render_changed
from .rendering.finalizer import (
    AudioFinalizationError,
    FinalizedMedia,
    audio_clips_from_metadata,
    cut_clips,
    ffmpeg_available,
)
from .rendering.progress import finalize_seconds
from .schemas import AudioClip, RenderProgress, ValidationIssue
from .telemetry import record as record_telemetry

if TYPE_CHECKING:
    from .rendering import RenderManager, _ActiveJob

_logger = logging.getLogger(__name__)
_ACTIVE_STAGES = {"preparing", "running", "encoding", "verifying"}
_MAX_ARTIFACT_BYTES = 4 * 1024 * 1024 * 1024
_CANCEL_RETRY_SECONDS = 30
_CANCEL_RETRY_LIMIT = 300  # An unreachable renderer is asked less and less often, but never forgotten.
_CANCEL_DONE = {"remoteCancelPending": False, "remoteCancelRetryAt": None, "remoteCancelAttempts": 0}


def offline_limit_seconds() -> float:
    return get_settings().render.renderer_offline_seconds


def discard_wait_seconds() -> float:
    return get_settings().render.renderer_discard_seconds


def poll_seconds() -> float:
    return get_settings().render.renderer_poll_seconds


def idempotency_key(job_id: str) -> str:
    return f"studio-{job_id}"


class _Stop(Exception):
    """The job reached a final state; the runner has nothing more to do."""


class RemoteRenderRunner:
    def __init__(self, manager: RenderManager, client_factory=RemoteRenderer.from_environment) -> None:
        self.manager = manager
        self.client_factory = client_factory

    # Records -------------------------------------------------------------------------------------------------------
    def _record(self, job_id: str) -> tuple[str, bool, dict[str, Any], str | None, str | None, str | None] | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            return (record.status, record.cancel_requested, dict(record.request_data or {}), record.message, record.owner_id,
                    record.project_id)

    def _update(self, job_id: str, *, states: tuple[str, ...] = ("queued", "running"), allow_cancelled: bool = False,
                status: str | None = None, message: str | None | type[_Stop] = _Stop,
                metadata: dict[str, Any] | None = None) -> bool:
        """Change the record only while it is still in `states` (and not cancelled unless allowed)."""
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return False
            values: dict[str, Any] = {"updated_at": datetime.now(UTC)}
            if status is not None:
                values["status"] = status
            if message is not _Stop:
                values["message"] = message
            if metadata:
                values["request_data"] = {**(record.request_data or {}), **metadata}
            query = update(RenderJobRecord).where(RenderJobRecord.id == job_id, RenderJobRecord.status.in_(states))
            if not allow_cancelled:
                query = query.where(RenderJobRecord.cancel_requested.is_(False))
            changed = bool(session.execute(query.values(**values).execution_options(synchronize_session=False)).rowcount)
        if changed:
            notify_render_changed(job_id)
        return changed

    def _cancelled(self, job_id: str, active: _ActiveJob) -> bool:
        return active.cancelled.is_set() or self.manager._cancel_requested(job_id)

    def _stopping(self, job_id: str, active: _ActiveJob) -> bool:
        return active.stopping.is_set() and not self._cancelled(job_id, active)

    def _log(self, job_id: str, text: str) -> None:
        try:
            with (self.manager._job_dir(job_id) / "render.log").open("a", encoding="utf-8", errors="replace") as log:
                log.write(text if text.endswith("\n") else text + "\n")
        except OSError:
            _logger.warning("Could not append to the log of render %s", job_id)

    def _fail(self, job_id: str, message: str, diagnostics: list[ValidationIssue] | None = None) -> None:
        self._log(job_id, f"\nRender failed: {message}")
        self.manager._set_status(job_id, "failed", message, diagnostics=diagnostics)
        raise _Stop

    # Entry point ----------------------------------------------------------------------------------------------------
    def run(self, job_id: str, active: _ActiveJob) -> None:
        state = self._record(job_id)
        if state is None:
            return
        status, cancel_requested, metadata, _, owner_id, project_id = state
        remote_id = metadata.get("remoteJobId")
        if status == "cancelled" or cancel_requested:
            if remote_id and metadata.get("remoteCancelPending"):
                self._forward_cancel(job_id, remote_id, active)
            return
        if status not in {"queued", "running"}:
            return
        if self._stopping(job_id, active):
            return
        started = time.monotonic()
        outcome = "interrupted"
        try:
            if recorded_audio_blocked(metadata, owner_id=owner_id, project_id=project_id):
                self._fail(job_id, AUDIO_RENDER_UNAVAILABLE)
            try:
                client = self.client_factory()
            except RendererUnavailable as error:
                self._fail(job_id, str(error))
            remote_id = remote_id or self._submit(job_id, client, metadata, active)
            self._follow(job_id, client, remote_id, active)
        except _Stop:
            pass
        except Exception as error:  # The record reports the failure; the editor stays usable.
            if self._stopping(job_id, active):
                return
            _logger.exception("Remote render %s failed unexpectedly", job_id)
            try:
                self._fail(job_id, f"The remote render could not be completed: {type(error).__name__}: {error}")
            except _Stop:
                pass
        finally:
            final = self._record(job_id)
            outcome = final[0] if final else "missing"
            record_telemetry("remote_render_finished", job_id=job_id, outcome=outcome,
                             duration_ms=round((time.monotonic() - started) * 1000))

    # Submission -----------------------------------------------------------------------------------------------------
    def _payload(self, job_id: str, metadata: dict[str, Any]) -> dict[str, Any]:
        snapshot = json.loads((self.manager._job_dir(job_id) / "request.json").read_text(encoding="utf-8"))
        payload = {"graph": snapshot["graph"], "timeline": snapshot["timeline"], "scene": snapshot["scene"]}
        # The project ID is part of the compiled scene's identity, so the renderer compiles with the same one.
        project = metadata.get("irProjectId", metadata.get("projectId"))
        for key, value in (("projectId", project), ("sceneId", snapshot.get("sceneId")),
                           ("revision", snapshot.get("revision")), ("sceneName", snapshot.get("sceneName")),
                           ("rendererBackend", metadata.get("rendererBackend")),
                           ("formulas", metadata.get("formulas")), ("renderRange", metadata.get("renderRange")),
                           ("forceRerender", metadata.get("forceRerender") or None)):
            if value is not None:
                payload[key] = value
        return payload

    def _submit(self, job_id: str, client: RemoteRenderer, metadata: dict[str, Any], active: _ActiveJob) -> str:
        if not (self.manager._job_dir(job_id) / "request.json").is_file():
            self._fail(job_id, "The saved render request is unavailable. Render the scene again.")
        payload = self._payload(job_id, metadata)
        offline_since: float | None = None
        while True:
            if self._cancelled(job_id, active):
                self._update(job_id, allow_cancelled=True, message="Render cancelled before it reached the renderer.")
                raise _Stop
            if active.stopping.is_set():
                raise _Stop
            try:
                answer = client.submit(payload, idempotency_key(job_id),
                                       production_export=bool(metadata.get("productionExport")))
                break
            except RendererRejected as error:
                if error.status < 500:
                    self._fail(job_id, _rejection_message(client, error), _issues(error.detail))
                reason = str(error)
            except RendererUnavailable as error:
                reason = str(error)
            offline_since = offline_since or time.monotonic()
            if time.monotonic() - offline_since > offline_limit_seconds():
                self._fail(job_id, f"The render did not start: {reason}")
            self._update(job_id, states=("queued",), message=f"Waiting for your renderer. {reason}")
            active.wait(3)
        remote_id = str(answer.get("id", ""))
        if not remote_id:
            self._fail(job_id, "The renderer accepted the render without a job ID.")
        self._log(job_id, f"Sent to renderer \"{client.name}\" ({client.config.host}) as job {remote_id}.")
        if not self._update(job_id, metadata={"remoteJobId": remote_id, "renderer": client.name,
                                              "rendererHost": client.config.host}):
            # Cancelled while the request was in flight: stop the remote job too.
            self._update(job_id, states=("cancelled",), allow_cancelled=True,
                         metadata={"remoteJobId": remote_id, "remoteCancelPending": True})
            self._forward_cancel(job_id, remote_id, active)
            raise _Stop
        return remote_id

    # Following ------------------------------------------------------------------------------------------------------
    def _mirror(self, job_id: str, client: RemoteRenderer, remote: dict[str, Any]) -> None:
        state = self._record(job_id)
        if state is None or state[1] or state[0] not in {"queued", "running"}:
            return
        status, _, metadata, current_message, _, _ = state
        detail = remote.get("message") or ""
        if remote.get("status") == "queued":
            target, stage = "queued", None
            message = f"Queued on {client.name}. {detail}".strip()
        else:
            target, stage = "running", remote.get("stage") if remote.get("stage") in _ACTIVE_STAGES else "running"
            message = f"On {client.name}: {detail}".strip() if detail else f"Rendering on {client.name}."
        changes: dict[str, Any] = {}
        if target == "running":
            if metadata.get("renderStage") != stage:
                changes["renderStage"] = stage
            attempt = remote.get("attempt") or metadata.get("renderAttempts") or 1
            if metadata.get("renderAttempts") != attempt:
                changes["renderAttempts"] = attempt
            progress = _progress(remote.get("progress"))
            if progress is not None and metadata.get("progress") != progress:
                changes["progress"] = progress
            limit = remote.get("limitSeconds")
            if isinstance(limit, int) and limit > 0 and metadata.get("renderLimitSeconds") != limit:
                changes["renderLimitSeconds"] = limit
        if status == target and not changes and current_message == message:
            return
        self._update(job_id, status=target, message=message, metadata=changes or None)

    def _follow(self, job_id: str, client: RemoteRenderer, remote_id: str, active: _ActiveJob) -> None:
        offline_since: float | None = None
        while True:
            if self._cancelled(job_id, active):
                self._update(job_id, states=("cancelled",), allow_cancelled=True, metadata={"remoteCancelPending": True})
                self._forward_cancel(job_id, remote_id, active)
                raise _Stop
            if active.stopping.is_set():
                raise _Stop
            try:
                remote = client.job(remote_id)
                offline_since = None
            except RendererRejected as error:
                if error.status == 404:
                    self._fail(job_id, f'Your renderer "{client.name}" no longer has this render (it may have been '
                                       "reset or cleaned up). Render the scene again.")
                remote, reason = None, str(error)
            except RendererUnavailable as error:
                remote, reason = None, str(error)
            if remote is None:
                offline_since = offline_since or time.monotonic()
                if time.monotonic() - offline_since > offline_limit_seconds():
                    self._fail(job_id, f"Lost contact with the renderer while it worked on this render. {reason} "
                                       "Render the scene again once the renderer is back.")
                self._update(job_id, message=f"Reconnecting to your renderer. {reason}")
                active.wait(3)
                continue
            status = remote.get("status")
            if status in {"queued", "running"}:
                self._mirror(job_id, client, remote)
                active.wait(poll_seconds() if status == "running" else max(poll_seconds(), 2))
                continue
            if status == "succeeded":
                self._collect(job_id, client, remote_id, active)
            self._copy_logs(job_id, client, remote_id)
            self._discard(job_id, client, remote_id)
            message = remote.get("message") or ("The renderer cancelled this render." if status == "cancelled"
                                                 else "The render failed on the renderer.")
            self._fail(job_id, f"{message} (on {client.name})", _issues(remote.get("diagnostics")))

    # Collection -----------------------------------------------------------------------------------------------------
    def _collect(self, job_id: str, client: RemoteRenderer, remote_id: str, active: _ActiveJob) -> None:
        state = self._record(job_id)
        if state is None:
            raise _Stop
        _, _, metadata, _, owner_id, project_id = state
        if recorded_audio_blocked(metadata, owner_id=owner_id, project_id=project_id):
            self._fail(job_id, AUDIO_RENDER_UNAVAILABLE)
        self._update(job_id, status="running", message=f"Downloading the verified MP4 from {client.name}.",
                     metadata={"renderStage": "verifying", "renderAttempts": metadata.get("renderAttempts") or 1})
        try:
            manifest = ArtifactManifest.model_validate(client.manifest(remote_id))
        except (RendererUnavailable, RendererRejected) as error:
            self._fail(job_id, f"The renderer finished, but its manifest could not be fetched: {error} "
                               "Render the scene again.")
        except ValidationError:
            self._fail(job_id, "The renderer sent a manifest this editor cannot read. Update both to the same release.")
        job_dir = self.manager._job_dir(job_id)
        code = (job_dir / "scene.py").read_text(encoding="utf-8")
        expected = {
            "the compiled scene": (manifest.identity.ir_digest, metadata.get("irDigest")),
            "the generated source": (manifest.identity.source_hash, hashlib.sha256(code.encode("utf-8")).hexdigest()),
            "the compiler release": (manifest.identity.compiler_version, metadata.get("compilerVersion")),
            "the render profile": (manifest.identity.render_profile, metadata.get("renderProfile")),
        }
        mismatched = [label for label, (remote_value, local_value) in expected.items() if remote_value != local_value]
        if mismatched:
            self._discard(job_id, client, remote_id)
            self._fail(job_id, f"The renderer's video does not match this scene ({', '.join(mismatched)} differ). "
                               "Update the renderer and this editor to the same Manim Studio release, then render again.")
        size = manifest.verification.size_bytes
        if not 1024 < size <= _MAX_ARTIFACT_BYTES:
            self._fail(job_id, "The renderer's manifest describes an implausible MP4 size.")
        if self._cancelled(job_id, active) or active.stopping.is_set():
            raise _Stop  # _follow forwards user cancellation; server shutdown detaches without cancelling.
        partial = job_dir / "output.mp4.part"
        output = job_dir / "output.mp4"
        try:
            digest, received = client.download(remote_id, partial, size)
        except (RendererUnavailable, RendererRejected) as error:
            partial.unlink(missing_ok=True)
            self._fail(job_id, f"The MP4 could not be downloaded from the renderer: {error} Render the scene again.")
        with partial.open("rb") as artifact:
            signature = artifact.read(8)[4:8]
        if received != size or digest != manifest.verification.sha256 or signature != b"ftyp":
            partial.unlink(missing_ok=True)
            self._fail(job_id, "The downloaded MP4 does not match the renderer's manifest (size or SHA-256 differ). "
                               "Render the scene again.")
        partial.replace(output)
        self._copy_logs(job_id, client, remote_id)
        # Owned project audio and captions are added here, exactly as for a local render (shared RenderFinalizer).
        clips = audio_clips_from_metadata(metadata)
        media = self._finalize_media(job_id, job_dir, output, clips, metadata, manifest) if clips else FinalizedMedia()
        identity = manifest.identity
        if media.asset_hashes:
            identity = identity.model_copy(update={"asset_hashes": {**identity.asset_hashes, **media.asset_hashes}})
        updates: dict[str, Any] = {
            "job_id": job_id, "project_id": metadata.get("irProjectId", metadata.get("projectId")),
            "scene_id": metadata.get("sceneId"), "revision": metadata.get("revision"), "artifact": str(output),
            "identity": identity,
            "layers": media.layers or manifest.layers,
            "renderer": RendererProvenance(name=client.name, host=client.config.host, remoteJobId=remote_id,
                                           downloadedAt=datetime.now(UTC)),
        }
        if media.verification is not None:
            updates["verification"] = media.verification
        local = manifest.model_copy(update=updates)
        if self._cancelled(job_id, active) or active.stopping.is_set():
            output.unlink(missing_ok=True)
            raise _Stop
        published = self.manager._publish_output(
            job_id, output, local, extra_metadata=media.extra_metadata(), subtitles=media.subtitles or None
        )
        if published is None or published.status != "succeeded":
            output.unlink(missing_ok=True)
            raise _Stop
        self._log(job_id, f"\nDownloaded output.mp4 ({received} bytes) from {client.name}; SHA-256 {digest} matches the "
                          "renderer's manifest.")
        self._discard(job_id, client, remote_id)
        raise _Stop

    def _finalize_media(self, job_id: str, job_dir: Path, output: Path, clips: list[AudioClip],
                        metadata: dict[str, Any], manifest: ArtifactManifest) -> FinalizedMedia:
        """Mux owned project audio into the downloaded MP4 and write captions; the render fails with the reason."""
        finalizer = self.manager.finalizer
        inputs = finalizer.audio_inputs_dir(job_id)
        try:
            materialized, hashes = finalizer.materialize_audio(metadata.get("projectId"), clips, inputs)
            if materialized and not ffmpeg_available():
                raise AudioFinalizationError("FFmpeg is required on this machine to add audio tracks to remote renders.")
            if part := metadata.get("renderRange"):
                materialized = cut_clips(materialized, part["start"], part["end"])
                clips = [clip for clip, _ in materialized]
            timeout = max(float(self.manager.timeout_seconds), finalize_seconds(max(
                [manifest.verification.duration, *(clip.start + (clip.duration or 0) for clip in clips)])))
            with (job_dir / "render.log").open("a", encoding="utf-8", errors="replace") as log:
                media = finalizer.finalize(job_dir=job_dir, output_path=output, clips=clips, materialized=materialized,
                                           timeout=timeout, verify_timeout=timeout, log=log)
            if media.verification is not None:
                verify_profile(media.verification, metadata.get("renderProfile") or {})
            media.asset_hashes = hashes
            if manifest.identity.environment.cacheable:
                media.layers = finalizer.layers(manifest.identity, materialized)
            return media
        except _Stop:
            raise
        except Exception as error:  # The job record reports why; the downloaded silent MP4 is not published.
            output.unlink(missing_ok=True)
            self._fail(job_id, f"The video was downloaded, but its audio tracks could not be added: {error}")
            raise  # Unreachable: _fail raises _Stop.
        finally:
            shutil.rmtree(inputs, ignore_errors=True)

    def _copy_logs(self, job_id: str, client: RemoteRenderer, remote_id: str) -> None:
        try:
            logs = client.logs(remote_id)
        except (RendererUnavailable, RendererRejected) as error:
            self._log(job_id, f"\nThe renderer's log could not be fetched: {error}")
            return
        state = self._record(job_id)
        if state and state[2].get("remoteLogsCopied") == remote_id:
            return
        self._log(job_id, f"\n--- Log from renderer \"{client.name}\", job {remote_id} ---\n{logs[-512 * 1024:]}"
                          "\n--- End of renderer log ---")
        self._update(job_id, states=("queued", "running", "failed", "cancelled", "succeeded"), allow_cancelled=True,
                     metadata={"remoteLogsCopied": remote_id})

    def _discard(self, job_id: str, client: RemoteRenderer, remote_id: str) -> None:
        """Delete the renderer's copy once this editor holds what it needs.

        A cancelled job answers 409 until the renderer has stopped Manim (its supervisor waits up to 12 seconds), so
        keep asking for a while."""
        deadline = time.monotonic() + discard_wait_seconds()
        while True:
            try:
                client.delete(remote_id)
                return
            except RendererRejected as error:
                if error.status == 404:
                    return
                if error.status == 409 and time.monotonic() < deadline:
                    time.sleep(1)
                    continue
                reason = error
            except RendererUnavailable as error:
                reason = error
            self._log(job_id, f"The renderer kept its copy of job {remote_id} ({reason}).")
            return

    # Cancellation ---------------------------------------------------------------------------------------------------
    def _forward_cancel(self, job_id: str, remote_id: str, active: _ActiveJob) -> None:
        state = self._record(job_id)
        retry_at = (state[2].get("remoteCancelRetryAt") if state else None)
        if retry_at and datetime.fromisoformat(retry_at) > datetime.now(UTC):
            return
        try:
            client = self.client_factory()
            sent_to = state[2].get("rendererHost") if state else None
            if sent_to and client.config.host != sent_to:
                # Another renderer is connected now. It does not have this job and must not be told about it.
                self._defer_cancel(job_id, f"The job is on {sent_to}, and {client.config.host} is connected now.",
                                   f"Cancelled. The renderer at {sent_to} will be told to stop when you connect to it again.")
                return
            client.cancel(remote_id)
            for _ in range(30):  # The renderer stops Manim within seconds; then its files can go.
                remote = client.job(remote_id)
                if remote.get("status") not in {"queued", "running"}:
                    break
                time.sleep(0.5)
            self._copy_logs(job_id, client, remote_id)
            self._discard(job_id, client, remote_id)
            self._log(job_id, f"\nCancelled job {remote_id} on renderer \"{client.name}\".")
            self._update(job_id, states=("cancelled",), allow_cancelled=True,
                         metadata=_CANCEL_DONE)
        except RendererRejected as error:
            if error.status == 404:  # The renderer no longer has it: nothing left to stop.
                self._update(job_id, states=("cancelled",), allow_cancelled=True, metadata=_CANCEL_DONE)
                return
            self._defer_cancel(job_id, str(error))
        except RendererUnavailable as error:
            self._defer_cancel(job_id, str(error))

    def _defer_cancel(self, job_id: str, reason: str,
                      message: str = "Cancelled. The renderer will be told to stop when it is reachable.") -> None:
        state = self._record(job_id)
        attempts = int((state[2].get("remoteCancelAttempts") if state else None) or 0)
        wait = min(_CANCEL_RETRY_LIMIT, _CANCEL_RETRY_SECONDS * 2 ** min(attempts, 10))
        retry_at = (datetime.now(UTC) + timedelta(seconds=wait)).isoformat()
        if state is None or not attempts or state[3] != message:  # Every retry would fill the log.
            self._log(job_id, f"Could not tell the renderer to stop yet; retrying. {reason}")
        self._update(job_id, states=("cancelled",), allow_cancelled=True, message=message,
                     metadata={"remoteCancelPending": True, "remoteCancelRetryAt": retry_at,
                               "remoteCancelAttempts": attempts + 1})


def _progress(value: Any) -> dict[str, Any] | None:
    """The renderer's progress, if it is a release that reports one."""
    try:
        return RenderProgress.model_validate(value).model_dump(mode="json", by_alias=True) if value else None
    except ValidationError:
        return None


def _issues(detail: Any) -> list[ValidationIssue]:
    if not isinstance(detail, list):
        return []
    issues = []
    for item in detail[:50]:
        try:
            issues.append(ValidationIssue.model_validate(item))
        except ValidationError:
            continue
    return issues


def _rejection_message(client: RemoteRenderer, error: RendererRejected) -> str:
    if isinstance(error.detail, str):
        return f'Your renderer "{client.name}" refused the render: {error.detail}'
    if error.status == 422:
        return f'Your renderer "{client.name}" could not compile this scene. Check the highlighted blocks.'
    return f'Your renderer "{client.name}" refused the render ({error.status}).'
