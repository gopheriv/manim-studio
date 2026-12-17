"""Supervised ManimCE subprocess execution, sandbox invocation, label capture, and visual assessment."""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from ..account_quotas import release_render_slot
from ..compiler import _var
from ..config import get_settings
from ..engine import get_engine
from ..ir import AnimationSceneIR
from ..models import ProjectRecord, RenderJobRecord
from ..observability.logging import bind_request_id, current_request_id
from ..render_identity import ArtifactManifest, VideoVerification, canonical_hash, content_hash, verify_profile
from ..schemas import AudioClip, ProjectAsset, ValidationIssue
from ..services.audio import build_subtitles, mux_audio_tracks
from ..telemetry import elapsed_ms, stage
from ..telemetry import record as record_telemetry
from ..visual.contract import VisualReport
from .diagnostics import SANDBOX_BUSY, _record_sandbox_memory, _runtime_diagnostics, sandbox_required
from .models import (
    _CANDIDATE_BUDGET_MESSAGE,
    _NATIVE_LOCK,
    CandidateRenderBudgetExceeded,
    JobStatus,
    RenderJob,
    _ActiveJob,
    _candidate_budget_issue,
    _candidate_budget_remaining,
)

if TYPE_CHECKING:
    from .manager import RenderManager

_logger = logging.getLogger(__name__)
_APP_DIR = Path(__file__).resolve().parents[1]
_API_ROOT = Path(__file__).resolve().parents[2]


class RenderExecutionRunner:
    def __init__(self, manager: RenderManager) -> None:
        self.manager = manager

    def run(self, job_id: str, quality: str, active: _ActiveJob) -> None:
        from .. import rendering as rendering_pkg

        if active.cancelled.is_set() or self.manager._cancel_requested(job_id):
            self.manager._set_status(job_id, "cancelled", "Render cancelled before it started.")
            return
        if active.stopping.is_set():
            return
        job_dir = self.manager._job_dir(job_id)
        log_path = job_dir / "render.log"
        job = self.manager._begin_attempt(job_id)
        if job is None:
            return
        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            metadata = dict(record.request_data or {}) if record else {}
        stored_req_id = metadata.get("requestId")
        req_id = current_request_id() or (stored_req_id if isinstance(stored_req_id, str) and stored_req_id else None)
        with bind_request_id(req_id):
            self._run_attempt(job_id, quality, active, job, metadata, job_dir, log_path)

    def _run_attempt(
        self,
        job_id: str,
        quality: str,
        active: _ActiveJob,
        job: RenderJob,
        metadata: dict[str, Any],
        job_dir: Path,
        log_path: Path,
    ) -> None:
        from .. import rendering as rendering_pkg

        started = time.monotonic()
        deadline = job.budget_deadline
        queue_delay_ms = None
        if job.attempt == 1:
            created_at = job.created_at if job.created_at.tzinfo else job.created_at.replace(tzinfo=UTC)
            queue_delay_ms = max(0, round((datetime.now(UTC) - created_at).total_seconds() * 1000))
        record_telemetry("render_started", job_id=job_id, attempt=job.attempt, queue_delay_ms=queue_delay_ms)
        final_job: RenderJob | None = job
        error_type = None
        native_duration_ms = None
        diagnostics: list[ValidationIssue] = []
        media_dir = job_dir / f"media-{job.attempt}"
        output_path = job_dir / "output.mp4"
        audio_inputs_dir = job_dir / "audio_inputs"
        renderer_backend = str(metadata.get("rendererBackend") or "cairo")
        raw_audio_tracks = metadata.get("audioTracks") or []
        audio_clips = [AudioClip.model_validate(item) for item in raw_audio_tracks] if raw_audio_tracks else []
        active_audio_clips = [clip for clip in audio_clips if not clip.muted]
        try:
            if renderer_backend == "opengl" and sandbox_required():
                raise RuntimeError(
                    "OpenGL GPU rendering is unavailable inside the CPU container sandbox. "
                    "Switch to Cairo or a GPU remote renderer."
                )
            if sandbox_required():  # Local mode keeps every attempt's media for inspection.
                self.manager._remove_earlier_attempts(job_dir, media_dir)
            media_dir.mkdir()
            command = get_engine().render_command(job_dir / "scene.py", media_dir, quality, renderer=renderer_backend)
            env = self.manager._renderer_environment()
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            code = (job_dir / "scene.py").read_text(encoding="utf-8")
            materialized_audio, audio_asset_hashes = self._materialize_audio_clips(
                job.project_id,
                active_audio_clips,
                audio_inputs_dir,
            )
            identity = rendering_pkg.render_identity(
                code,
                ir_digest=metadata.get("irDigest"),
                compiler=metadata.get("compilerVersion"),
                profile=metadata.get("renderProfile"),
                renderer=renderer_backend,
                asset_hashes=audio_asset_hashes or None,
            )
            if renderer_backend == "cairo":
                command = self.manager._frame_capture_command(
                    command, job_dir, media_dir, identity.ir_digest, identity.render_profile
                )
            if sandbox_required():
                command = self.manager._sandbox_command(
                    job_dir / "scene.py",
                    media_dir,
                    quality,
                    timeout=_candidate_budget_remaining(deadline, self.manager.timeout_seconds),
                )
            _candidate_budget_remaining(deadline, self.manager.timeout_seconds)
            started_at = datetime.now(UTC)
            if active.cancelled.is_set() or self.manager._cancel_requested(job_id):
                final_job = self.manager._set_status(job_id, "cancelled", "Render cancelled during preparation.")
                return
            if active.stopping.is_set():
                return
            with log_path.open("a", encoding="utf-8", errors="replace") as log:
                log.write(f"\nStarting ManimCE renderer, attempt {job.attempt}.\n")
                log.write(f"Command: {' '.join(command)}\n\n")
                log.flush()
                final_job = self.manager._set_status(job_id, "running", "ManimCE is rendering the scene.", stage="running")
                if final_job is None or final_job.status != "running":
                    return
                supervisor = _APP_DIR / "render_supervisor.py"
                native_started = time.monotonic()
                process = rendering_pkg.subprocess.Popen(
                    [sys.executable, str(supervisor), str(job_dir), _NATIVE_LOCK, *command],
                    cwd=job_dir,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    text=True,
                    creationflags=creationflags,
                    start_new_session=os.name != "nt",
                )
                with self.manager.lock:
                    active.process = process
                encoding_marker = media_dir / "encoding.started"
                encoding_seen = False
                while True:
                    if not encoding_seen and encoding_marker.is_file():
                        self.manager._set_status(job_id, "running", "ManimCE is finalizing the MP4.", stage="encoding")
                        encoding_seen = True
                    if process.poll() is not None:
                        break
                    if active.cancelled.is_set() or self.manager._cancel_requested(job_id):
                        final_job = self.manager._set_status(job_id, "cancelled", "Render cancelled.")
                        return
                    if active.stopping.is_set():
                        return
                    if time.monotonic() - started > self.manager.timeout_seconds:
                        raise TimeoutError(f"Render exceeded the {self.manager.timeout_seconds}-second limit.")
                    try:
                        process.wait(timeout=_candidate_budget_remaining(deadline, 0.25))
                    except subprocess.TimeoutExpired:
                        pass
                return_code = process.returncode
                native_duration_ms = elapsed_ms(native_started)
                _record_sandbox_memory(job_id, job.attempt or 1, media_dir)
                if active.cancelled.is_set() or self.manager._cancel_requested(job_id):
                    final_job = self.manager._set_status(job_id, "cancelled", "Render cancelled.")
                    return
                if active.stopping.is_set():
                    return
                if return_code == SANDBOX_BUSY:  # Not a scene problem: no sandbox slot became free in time.
                    raise RuntimeError("The render service stayed busy for two minutes. Render the scene again in a minute.")
                if return_code != 0:
                    diagnostics = _runtime_diagnostics(job_dir, log_path)
                    raise RuntimeError(f"ManimCE exited with code {return_code}.")
                final_job = self.manager._set_status(job_id, "running", "Checking the MP4 and assessing frames.", stage="verifying")
                if final_job is None or final_job.status != "running":
                    return
                trace = job_dir / "native-labels.json"
                trace.unlink(missing_ok=True)
                attempt_trace = media_dir / trace.name
                if attempt_trace.is_file():
                    attempt_trace.replace(trace)
                candidates = sorted(media_dir.rglob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
                candidates = [
                    path for path in candidates
                    if path.is_file() and path.stat().st_size > 1024 and "partial_movie_files" not in path.parts
                ]
                if not candidates:
                    raise RuntimeError("ManimCE finished without producing a verified MP4 artifact.")
                with candidates[0].open("rb") as artifact:
                    if artifact.read(8)[4:8] != b"ftyp":
                        raise RuntimeError("ManimCE output did not contain a valid MP4 file signature.")
                shutil.copy2(candidates[0], output_path)
                has_audio = False
                has_subtitles = False
                if materialized_audio:
                    log.write(f"\nMuxing {len(materialized_audio)} audio track(s) into output.mp4...\n")
                    log.flush()
                    muxed_path = job_dir / "output-muxed.mp4"
                    mux_audio_tracks(
                        output_path,
                        materialized_audio,
                        muxed_path,
                        timeout=_candidate_budget_remaining(deadline, min(120.0, float(self.manager.timeout_seconds))),
                    )
                    muxed_path.replace(output_path)
                    has_audio = True
                if any(clip.caption_text and clip.caption_text.strip() for clip in active_audio_clips):
                    (job_dir / "subtitles.srt").write_text(build_subtitles(active_audio_clips, "srt"), encoding="utf-8")
                    (job_dir / "subtitles.vtt").write_text(build_subtitles(active_audio_clips, "vtt"), encoding="utf-8")
                    has_subtitles = True
                with stage("artifact_verification", job_id=job_id, attempt=job.attempt):
                    if deadline is None:
                        verification = rendering_pkg.verify_video(output_path, self.manager.timeout_seconds)
                    else:
                        remaining = _candidate_budget_remaining(deadline, self.manager.timeout_seconds)
                        verification = rendering_pkg.verify_video(
                            output_path, self.manager.timeout_seconds, deadline=time.monotonic() + remaining
                        )
                    verify_profile(verification, identity.render_profile)
                with stage("visual_evaluation", job_id=job_id, attempt=job.attempt) as observation:
                    visual_report = self.manager._assess_output(
                        output_path,
                        verification,
                        identity.ir_digest,
                        identity.render_profile,
                        timeout=_candidate_budget_remaining(deadline, 30),
                    )
                    observation.update(
                        visual_status=visual_report.status,
                        sampled_frames=len(visual_report.samples),
                        finding_count=len(visual_report.findings) + visual_report.omitted_findings,
                    )
                environment_after = rendering_pkg.capture_environment(code, renderer=renderer_backend)
                if active.cancelled.is_set() or self.manager._cancel_requested(job_id):
                    final_job = self.manager._set_status(job_id, "cancelled", "Render cancelled during verification.")
                    return
                if active.stopping.is_set():
                    return
                _candidate_budget_remaining(deadline, self.manager.timeout_seconds)
                manifest = ArtifactManifest(
                    jobId=job_id,
                    projectId=metadata.get("irProjectId", metadata.get("projectId", job.project_id)),
                    sceneId=job.scene_id,
                    revision=job.revision,
                    identity=identity,
                    startedAt=started_at,
                    completedAt=datetime.now(UTC),
                    artifact=str(output_path),
                    verification=verification,
                    environmentStable=identity.environment == environment_after,
                    diagnostics=identity.environment.findings + environment_after.findings,
                    visualReport=visual_report,
                )
                extra_meta = {"hasAudio": has_audio, "hasSubtitles": has_subtitles} if (has_audio or has_subtitles) else None
                final_job = self.manager._publish_output(job_id, output_path, manifest, extra_metadata=extra_meta)
                if final_job is None or final_job.status != "succeeded":
                    return
                log.write(f"\nVerified output.mp4 ({(job_dir / 'output.mp4').stat().st_size} bytes) in {time.monotonic() - started:.1f}s.\n")
                log.write(f"Visual assessment: {visual_report.status}, {len(visual_report.samples)} sampled frames.\n")
        except Exception as error:  # The job record reports the failure; the API worker remains available.
            if active.stopping.is_set() and not (active.cancelled.is_set() or self.manager._cancel_requested(job_id)):
                return
            error_type = type(error).__name__
            if isinstance(error, CandidateRenderBudgetExceeded) or (
                deadline is not None and datetime.now(UTC) >= deadline
            ):
                error = CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
                error_type = type(error).__name__
                diagnostics = [_candidate_budget_issue()]
            try:
                with log_path.open("a", encoding="utf-8", errors="replace") as log:
                    log.write(f"\nRender failed: {type(error).__name__}: {error}\n")
            except OSError:
                _logger.warning("Could not append the failure to render %s logs", job_id)
            status: JobStatus = "cancelled" if active.cancelled.is_set() else "failed"
            # A quota refusal at publication reads as the API would phrase it, not "429: ...".
            message = error.detail if isinstance(error, HTTPException) and isinstance(error.detail, str) else str(error)
            final_job = self.manager._set_status(job_id, status, message, diagnostics=diagnostics)
        finally:
            if active.process is not None:
                self.manager._stop_supervised_render(active.process)
            active.process = None
            shutil.rmtree(audio_inputs_dir, ignore_errors=True)
            outcome = final_job.status if final_job is not None else "missing"
            if sandbox_required():
                shutil.rmtree(media_dir, ignore_errors=True)
                if outcome != "succeeded":
                    output_path.unlink(missing_ok=True)
                release_render_slot(job_id)
            record_telemetry(
                "render_finished",
                job_id=job_id,
                attempt=job.attempt,
                outcome="interrupted" if outcome == "running" else outcome,
                duration_ms=elapsed_ms(started),
                native_duration_ms=native_duration_ms,
                error_type=error_type,
            )

    def _materialize_audio_clips(
        self,
        project_id: str | None,
        clips: list[AudioClip],
        dest_dir: Path,
    ) -> tuple[list[tuple[AudioClip, Path]], dict[str, str]]:
        """Materialize project-owned audio assets into ``dest_dir`` and return deterministic hashes."""
        if not clips:
            return [], {}
        if not project_id:
            raise RuntimeError("Audio tracks require a saved project with uploaded audio assets.")
        from .. import rendering as rendering_pkg
        from ..api_support import asset_location_is_owned

        with rendering_pkg.session_scope() as session:
            record = session.get(ProjectRecord, project_id)
            raw_assets = (record.document or {}).get("assets", []) if record is not None else []
        assets_by_id = {
            asset.id: asset
            for raw in raw_assets
            for asset in [ProjectAsset.model_validate(raw)]
            if asset_location_is_owned(asset.location, project_id, asset.id)
        }
        dest_dir.mkdir(parents=True, exist_ok=True)
        store = self.manager.artifact_store
        materialized: list[tuple[AudioClip, Path]] = []
        hashes: dict[str, str] = {}
        for index, clip in enumerate(clips):
            asset = assets_by_id.get(clip.asset_id)
            if asset is None:
                raise RuntimeError(f"Audio asset '{clip.asset_id}' was not found in this project.")
            suffix = Path(asset.name).suffix or ".audio"
            local_source = store.local_path(asset.location)
            target = dest_dir / f"clip-{index}{suffix}"
            if local_source is not None and local_source.is_file():
                shutil.copy2(local_source, target)
            else:
                body = store.open(asset.location)
                try:
                    with target.open("wb") as out:
                        while chunk := body.read(1024 * 1024):
                            out.write(chunk)
                finally:
                    body.close()
            hashes[f"audio:{clip.id}"] = canonical_hash({
                "assetSha256": content_hash(target),
                "clip": clip.model_dump(mode="json", by_alias=True),
            })
            materialized.append((clip, target))
        return materialized, hashes

    @staticmethod
    def remove_earlier_attempts(job_dir: Path, current: Path) -> None:
        """A worker killed mid-render never cleans its media-N directory; the retry removes earlier attempts."""
        for earlier in job_dir.glob("media-*"):
            if earlier != current and re.fullmatch(r"media-\d+", earlier.name) and earlier.is_dir() and not earlier.is_symlink():
                shutil.rmtree(earlier, ignore_errors=True)

    def sandbox_command(self, source: Path, media: Path, quality: str, *, timeout: float | None = None) -> list[str]:
        socket_path = get_settings().render.sandbox_socket
        if sys.platform != "linux" or not socket_path or not Path(socket_path).is_absolute():
            raise RuntimeError("Hosted rendering requires a configured Linux render sandbox.")
        return [
            sys.executable,
            str(_APP_DIR / "sandbox_transport.py"),
            "client",
            socket_path,
            str(source),
            str(media),
            quality,
            str(max(1, min(600, math.floor(timeout or self.manager.timeout_seconds)))),
        ]

    def frame_capture_command(
        self,
        command: list[str],
        job_dir: Path,
        media_dir: Path,
        ir_digest: str | None,
        profile: dict[str, Any],
    ) -> list[str]:
        from .. import rendering as rendering_pkg

        source = job_dir / "scene.ir.json"
        if command[1:3] != ["-m", "manim"]:
            return command
        launcher = _APP_DIR / "native_label_capture.py"
        launcher_command = [command[0], str(launcher), str(media_dir / "encoding.started")]
        without_capture = [*launcher_command, "", *command[3:]]
        if not ir_digest or not source.is_file():
            return without_capture
        try:
            from ..visual.assessment import sample_plan
            from ..visual.labels import annotation_nodes
            from ..visual.layout import MAX_LAYOUT_OBJECTS, layout_nodes

            ir = AnimationSceneIR.model_validate_json(source.read_bytes())
            if ir.digest() != ir_digest or ir.backend.scene_class != "Scene":
                return without_capture
            labels = annotation_nodes(ir)
            layout = layout_nodes(ir)
            if not labels and not layout:
                return without_capture
            duration = max((event.end or event.start + event.duration for event in ir.events), default=0.2)
            fps = int(profile.get("frameRate", ir.config.frame_rate))
            targets: dict[int, dict[str, Any]] = {}
            for request in sample_plan(ir.events, duration, fps):
                if "scene_end" in request.reasons and request.time > 0:
                    continue
                index = math.ceil(request.time * fps - 0.0001)
                target = targets.setdefault(index, {"index": index, "requestedTime": request.time, "reasons": []})
                target["reasons"] = sorted(set(target["reasons"]) | set(request.reasons))
            plan = media_dir / "label-plan.json"
            rendering_pkg.atomic_json(
                plan,
                json.dumps(
                    {
                        "irDigest": ir_digest,
                        "duration": duration,
                        "variables": {node_id: _var(node_id) for node_id in labels[:32]},
                        "truncated": len(labels) > 32,
                        "layoutVariables": {node_id: _var(node_id) for node_id in layout[:MAX_LAYOUT_OBJECTS]},
                        "layoutTruncated": len(layout) > MAX_LAYOUT_OBJECTS,
                        "targets": list(targets.values()),
                    }
                ).encode(),
            )
            return [*launcher_command, str(plan.resolve()), *command[3:-2], "--disable_caching", *command[-2:]]
        except (ImportError, OSError, ValueError):
            return without_capture

    def assess_output(
        self,
        video: Path,
        verification: VideoVerification,
        ir_digest: str | None,
        profile: dict[str, Any],
        *,
        timeout: float,
    ) -> VisualReport:
        from .. import rendering as rendering_pkg

        source = video.with_name("scene.ir.json")
        if not source.is_file() or not ir_digest:
            return VisualReport.not_run("This job has no compiled scene snapshot for visual assessment.", ir_digest)
        payload = json.dumps(
            {
                "irDigest": ir_digest,
                "verification": verification.model_dump(by_alias=True),
                "background": profile.get("background", "#101722"),
            }
        ).encode()
        try:
            result = rendering_pkg.subprocess.run(
                [sys.executable, "-m", "app.visual.assessment", str(video.resolve()), str(source.resolve())],
                cwd=_API_ROOT,
                env=self.manager._renderer_environment(),
                input=payload,
                capture_output=True,
                check=True,
                timeout=min(timeout, self.manager.timeout_seconds),
            )
            report = VisualReport.model_validate_json(result.stdout)
            if report.ir_digest != ir_digest:
                raise ValueError("Visual report identity mismatch.")
            return report
        except subprocess.TimeoutExpired:
            return VisualReport.not_run("Visual assessment exceeded its time limit.", ir_digest)
        except (OSError, subprocess.SubprocessError, ValueError):
            return VisualReport.not_run("The visual assessment worker could not complete the frame checks.", ir_digest)

    @staticmethod
    def stop_supervised_render(process: subprocess.Popen[str]) -> None:
        if process.stdin is not None:
            process.stdin.close()
        if process.poll() is None:
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    @staticmethod
    def terminate_process(process: subprocess.Popen[str]) -> None:
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                try:
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                except OSError:
                    process.terminate()
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            process.wait()
