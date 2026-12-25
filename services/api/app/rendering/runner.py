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
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from fastapi import HTTPException

from ..account_quotas import release_render_slot
from ..audio_policy import AUDIO_RENDER_UNAVAILABLE, recorded_audio_blocked
from ..compiler import _var
from ..config import get_settings
from ..engine import get_engine
from ..ir import AnimationSceneIR
from ..models import RenderJobRecord
from ..native_progress import OPTIONS_FILE, read_options
from ..observability.logging import bind_request_id, current_request_id
from ..render_identity import ArtifactManifest, RenderIdentity, RenderLayers, VideoVerification, verify_profile
from ..schemas import AudioClip, RenderReuse, ValidationIssue
from ..telemetry import elapsed_ms, stage
from ..telemetry import record as record_telemetry
from ..visual.contract import VisualReport
from ..warm_native import WarmJob
from .diagnostics import (
    SANDBOX_BUSY,
    _record_sandbox_memory,
    failure_issues,
    finished_notes,
    sandbox_required,
    stopped_issues,
)
from .finalizer import AUDIO_INPUTS_DIR, AudioFinalizationError, FinalizedMedia, audio_clips_from_metadata, cut_clips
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
from .progress import ProgressReader, finalize_seconds, load_source_map, render_limits, scene_plan
from .reuse import Finished, keeps_animations, kept_animations, load_composition, load_visual, store_visual, write_options
from .warm_pool import warm_job_key

if TYPE_CHECKING:
    from .manager import RenderManager

_logger = logging.getLogger(__name__)
_APP_DIR = Path(__file__).resolve().parents[1]
_API_ROOT = Path(__file__).resolve().parents[2]


def _progress_metadata(reader: ProgressReader) -> dict[str, Any] | None:
    progress = reader.progress()
    return None if progress is None else {"progress": progress.model_dump(mode="json", by_alias=True)}


@dataclass
class _Attempt:
    """One attempt at a job: its fixed inputs, and what has happened so far."""

    job_id: str
    quality: str
    active: _ActiveJob
    job: RenderJob
    metadata: dict[str, Any]
    job_dir: Path
    media_dir: Path
    output_path: Path
    log_path: Path
    renderer: str
    deadline: datetime | None
    started: float
    final_job: RenderJob | None = None
    code: str = ""
    owner: str | None = None
    reader: ProgressReader | None = None
    silent_video: Path | None = None
    native_duration_ms: int | None = None
    diagnostics: list[ValidationIssue] = field(default_factory=list)
    options: dict[str, str] = field(default_factory=dict)  # The renderer and formula engine, where not the default.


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
            owner_id = record.owner_id if record else None
            # Recovery cannot rely on the caller's ContextVar; unknown jobs are never warm.
            metadata["_persistedOwner"] = record is None or owner_id is not None
        stored_req_id = metadata.get("requestId")
        req_id = current_request_id() or (stored_req_id if isinstance(stored_req_id, str) and stored_req_id else None)
        with bind_request_id(req_id), ExitStack() as attempt_scope:
            self._run_attempt(job_id, quality, active, job, metadata, job_dir, log_path,
                              owner_id=owner_id, attempt_scope=attempt_scope)

    def _run_attempt(
        self,
        job_id: str,
        quality: str,
        active: _ActiveJob,
        job: RenderJob,
        metadata: dict[str, Any],
        job_dir: Path,
        log_path: Path,
        *,
        owner_id: str | None,
        attempt_scope: ExitStack,
    ) -> None:
        from .. import rendering as rendering_pkg

        started = time.monotonic()
        deadline = job.budget_deadline
        queue_delay_ms = None
        if job.attempt == 1:
            created_at = job.created_at if job.created_at.tzinfo else job.created_at.replace(tzinfo=UTC)
            queue_delay_ms = max(0, round((datetime.now(UTC) - created_at).total_seconds() * 1000))
        record_telemetry("render_started", job_id=job_id, attempt=job.attempt, queue_delay_ms=queue_delay_ms)
        error_type = None
        media_dir = job_dir / f"media-{job.attempt}"
        output_path = job_dir / "output.mp4"
        audio_inputs_dir = job_dir / AUDIO_INPUTS_DIR
        renderer_backend = str(metadata.get("rendererBackend") or "cairo")
        run = _Attempt(job_id, quality, active, job, metadata, job_dir, media_dir, output_path, log_path, renderer_backend,
                       deadline, started, final_job=job)
        try:
            if recorded_audio_blocked(metadata, owner_id=owner_id, project_id=job.project_id):
                raise AudioFinalizationError(AUDIO_RENDER_UNAVAILABLE)
            # Only admitted renders cancel or delay standby, through final verification and cleanup.
            attempt_scope.enter_context(self.manager._warm_pool.foreground())
            active_audio_clips = audio_clips_from_metadata(metadata)
            if renderer_backend == "opengl" and sandbox_required():
                raise RuntimeError(
                    "OpenGL GPU rendering is unavailable inside the CPU container sandbox. "
                    "Switch to Cairo or a GPU remote renderer."
                )
            if sandbox_required():  # Local mode keeps every attempt's media for inspection.
                self.manager._remove_earlier_attempts(job_dir, media_dir)
            media_dir.mkdir()
            run.code = code = (job_dir / "scene.py").read_text(encoding="utf-8")
            materialized_audio, audio_asset_hashes = self.manager.finalizer.materialize_audio(
                job.project_id,
                active_audio_clips,
                audio_inputs_dir,
            )
            if renderer_backend == "opengl":
                run.options["renderer"] = renderer_backend
            if metadata.get("formulas") == "builtin":
                if sandbox_required():
                    raise RuntimeError("Built-in formulas are not available in the container sandbox, which has LaTeX.")
                run.options["formulas"] = "builtin"
            identity = rendering_pkg.render_identity(
                code,
                ir_digest=metadata.get("irDigest"),
                compiler=metadata.get("compilerVersion"),
                profile=metadata.get("renderProfile"),
                asset_hashes=audio_asset_hashes or None,
                **run.options,
            )
            if part := metadata.get("renderRange"):
                if sandbox_required():
                    raise RuntimeError("The container sandbox renders complete scenes only.")
                materialized_audio = cut_clips(materialized_audio, part["start"], part["end"])
                active_audio_clips = [clip for clip, _ in materialized_audio]
            layers = self.manager.finalizer.layers(identity, materialized_audio)
            started_at = datetime.now(UTC)
            with log_path.open("a", encoding="utf-8", errors="replace") as log:
                finished, reused = self._finished_before(run, identity, layers)
                if finished is None:
                    finished = self._draw(run, identity, log)
                if finished is None:
                    return
                if self._stopped(run, " during preparation" if reused else " during verification"):
                    return
                if reused:
                    log.write(f"\nReusing the verified {'MP4' if reused == 'composition' else 'silent video'} of an earlier "
                              f"render of the same scene (attempt {job.attempt}).\n")
                    run.final_job = self.manager._set_status(
                        job_id, "running", "Nothing in the picture changed. Finishing the MP4.", stage="verifying")
                    if run.final_job is None or run.final_job.status != "running":
                        return
                verification, visual_report = finished.verification, finished.report
                silent_verification = verification
                if reused == "composition":
                    media = FinalizedMedia(subtitles=finished.subtitles, reused=finished.metadata)
                else:
                    # Audio and captions are applied after the silent video was verified and its frames assessed, so
                    # sampled timestamps and native label traces keep matching; a changed MP4 is verified again.
                    output_seconds = max([verification.duration, *(
                        clip.start + (clip.duration or 0) for clip in active_audio_clips)])
                    finalizing = time.monotonic()
                    with stage("render_finalization", job_id=job_id, attempt=job.attempt, audio_tracks=len(materialized_audio)):
                        media = self.manager.finalizer.finalize(
                            job_dir=job_dir,
                            output_path=output_path,
                            clips=active_audio_clips,
                            materialized=materialized_audio,
                            timeout=_candidate_budget_remaining(deadline, finalize_seconds(output_seconds)),
                            verify_timeout=max(float(self.manager.timeout_seconds), finalize_seconds(output_seconds)),
                            log=log,
                        )
                    if reused == "visual" and media.has_audio:
                        log.write(f"Visual cache hit \N{EM DASH} remuxed audio in {time.monotonic() - finalizing:.1f}s.\n")
                if media.verification is not None:
                    verify_profile(media.verification, identity.render_profile)
                    verification = media.verification
                environment_after = rendering_pkg.capture_environment(code, **run.options)
                if self._stopped(run, " during verification"):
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
                    layers=layers if identity.environment.cacheable else None,
                )
                if run.silent_video is not None:
                    store_visual(manifest.model_copy(update={"verification": silent_verification}), run.owner,
                                 run.silent_video, job_dir / "native-labels.json")
                extra = dict(media.extra_metadata() or {})
                if reused:
                    extra["reused"] = reused
                if run.reader is not None and (progress := run.reader.progress()) is not None:
                    extra["progress"] = progress.model_copy(update={
                        "percent": 100.0, "eta_seconds": None, "current_label": None, "current_node_id": None,
                    }).model_dump(mode="json", by_alias=True)
                    if notes := finished_notes(job_dir, media_dir):
                        extra["diagnostics"] = [note.model_dump(mode="json", by_alias=True) for note in notes]
                run.final_job = self.manager._publish_output(
                    job_id,
                    output_path,
                    manifest,
                    extra_metadata=extra or None,
                    subtitles=media.subtitles or None,
                )
                if run.final_job is None or run.final_job.status != "succeeded":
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
                run.diagnostics = [_candidate_budget_issue()]
            try:
                with log_path.open("a", encoding="utf-8", errors="replace") as log:
                    log.write(f"\nRender failed: {type(error).__name__}: {error}\n")
            except OSError:
                _logger.warning("Could not append the failure to render %s logs", job_id)
            run.diagnostics = run.diagnostics or stopped_issues(error, job_dir, run.reader)
            status: JobStatus = "cancelled" if active.cancelled.is_set() else "failed"
            # A quota refusal at publication reads as the API would phrase it, not "429: ...".
            message = error.detail if isinstance(error, HTTPException) and isinstance(error.detail, str) else str(error)
            if status == "failed" and not run.diagnostics:
                run.diagnostics = [ValidationIssue(code="render.failed", message=message)]
            run.final_job = self.manager._set_status(job_id, status, message, diagnostics=run.diagnostics)
        finally:
            if active.process is not None:
                self.manager._stop_supervised_render(active.process)
            active.process = None
            shutil.rmtree(audio_inputs_dir, ignore_errors=True)
            outcome = run.final_job.status if run.final_job is not None else "missing"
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
                native_duration_ms=run.native_duration_ms,
                error_type=error_type,
            )

    def _stopped(self, run: _Attempt, moment: str = "") -> bool:
        """Whether the user cancelled or the server is shutting down; a cancelled job is recorded as such."""
        if run.active.cancelled.is_set() or self.manager._cancel_requested(run.job_id):
            run.final_job = self.manager._set_status(run.job_id, "cancelled", f"Render cancelled{moment}.")
            return True
        return run.active.stopping.is_set()

    def _finished_before(self, run: _Attempt, identity: RenderIdentity, layers: RenderLayers
                         ) -> tuple[Finished | None, RenderReuse | None]:
        """A finished video of the same inputs, unless this job asked to draw the scene again."""
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, run.job_id)
            run.owner = record.owner_id if record is not None else None
        if run.metadata.get("forceRerender") or not identity.environment.cacheable:
            return None, None
        with stage("render_reuse_lookup", job_id=run.job_id, attempt=run.job.attempt) as observation:
            found: Finished | None = load_composition(self.manager, run.job_id, layers, run.output_path)
            layer: RenderReuse | None = "composition" if found is not None else None
            if found is None:
                found = load_visual(identity, run.owner, run.output_path)
                layer = "visual" if found is not None else None
            observation.update(layer=layer or "none")
        return found, layer

    def _draw(self, run: _Attempt, identity: RenderIdentity, log: TextIO) -> Finished | None:
        """Let ManimCE draw the scene, then verify and assess the silent MP4. None when the job was stopped."""
        sandboxed = sandbox_required()
        command = get_engine().render_command(run.job_dir / "scene.py", run.media_dir, run.quality, renderer=run.renderer)
        scope = (run.metadata.get("projectId"), run.metadata.get("sceneId"))
        reusing = keeps_animations(run.metadata, run.renderer, sandboxed=sandboxed)
        with kept_animations(identity, run.owner, scope) if reusing else nullcontext(None) as partial:
            write_options(run.media_dir, partial, run.options.get("formulas", "latex"), identity.render_profile.get("frames"))
            if sandboxed:
                self.manager._frame_capture_command(command, run.job_dir, run.media_dir, identity.ir_digest, identity.render_profile)
                command = self.manager._sandbox_command(
                    run.job_dir / "scene.py",
                    run.media_dir,
                    run.quality,
                    timeout=_candidate_budget_remaining(run.deadline, self.manager.ceiling_seconds),
                )
            else:
                command = self.manager._frame_capture_command(
                    command, run.job_dir, run.media_dir, identity.ir_digest, identity.render_profile
                )
            return self._supervise(run, identity, command, log, observable=not sandboxed)

    def _supervise(self, run: _Attempt, identity: RenderIdentity, command: list[str], log: TextIO, *, observable: bool
                   ) -> Finished | None:
        from .. import rendering as rendering_pkg

        job_id, job_dir, media_dir, active, attempt = run.job_id, run.job_dir, run.media_dir, run.active, run.job.attempt
        _candidate_budget_remaining(run.deadline, self.manager.timeout_seconds)
        if self._stopped(run, " during preparation"):
            return None
        log.write(f"\nStarting ManimCE renderer, attempt {attempt}.\n")
        log.write(f"Command: {' '.join(command)}\n\n")
        log.flush()
        drawing = "ManimCE is rendering the scene."
        plan = scene_plan(run.code, load_source_map(job_dir), run.metadata)
        limits = render_limits(self.manager, plan, observable=observable)
        allowed = _candidate_budget_remaining(run.deadline, limits.ceiling)
        run.final_job = self.manager._set_status(job_id, "running", drawing, stage="running",
                                                 extra_metadata={"renderLimitSeconds": max(1, round(allowed))})
        if run.final_job is None or run.final_job.status != "running":
            return None
        run.reader = reader = ProgressReader(plan, media_dir, run.log_path, limits)
        native_started = time.monotonic()
        environment = self.manager._renderer_environment()
        # An idle interpreter with Manim already imported may take the job. It follows the same supervision.
        warm_key = warm_job_key(
            self.manager.queue_mode, identity, run.metadata.get("compiledSourceHash"), job_dir,
            owned=bool(run.metadata.get("_persistedOwner", True) or run.metadata.get("executionTarget") != "local"),
        )
        warm_job = WarmJob.for_command(job_dir, media_dir, command, identity.source_hash, "render") if warm_key else None
        process = self.manager._warm_pool.take(warm_key, warm_job, kind="render")
        if process is None:
            process = rendering_pkg.subprocess.Popen(
                [sys.executable, str(_APP_DIR / "render_supervisor.py"), str(job_dir), _NATIVE_LOCK, *command],
                cwd=job_dir,
                env=environment,
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
        with self.manager.lock:
            active.process = process
        encoding_marker = media_dir / "encoding.started"
        encoding_seen = False
        while True:
            if not encoding_seen and encoding_marker.is_file():
                self.manager._set_status(job_id, "running", "ManimCE is finalizing the MP4.", stage="encoding",
                                         extra_metadata=_progress_metadata(reader))
                encoding_seen = True
            if process.poll() is not None:
                break
            if self._stopped(run):
                return None
            reader.poll()
            if not encoding_seen and reader.due() is not None:
                self.manager._set_status(job_id, "running", drawing, stage="running",
                                         extra_metadata=_progress_metadata(reader))
            reader.check()
            try:
                process.wait(timeout=_candidate_budget_remaining(run.deadline, 0.25))
            except subprocess.TimeoutExpired:
                pass
        reader.poll()
        return_code = process.returncode
        run.native_duration_ms = elapsed_ms(native_started)
        _record_sandbox_memory(job_id, attempt or 1, media_dir)
        if self._stopped(run):
            return None
        if return_code == SANDBOX_BUSY:  # Not a scene problem: no sandbox slot became free in time.
            raise RuntimeError("The render service stayed busy for two minutes. Render the scene again in a minute.")
        if return_code != 0:
            run.diagnostics = failure_issues(job_dir, media_dir, run.log_path, return_code, reader)
            log.write(f"\nManimCE exited with code {return_code}.\n")
            raise RuntimeError(run.diagnostics[0].message)
        if warm_job is not None:
            self.manager._warm_pool.prime(warm_key, environment)
        run.final_job = self.manager._set_status(job_id, "running", "Checking the MP4 and assessing frames.", stage="verifying",
                                                 extra_metadata=_progress_metadata(reader))
        if run.final_job is None or run.final_job.status != "running":
            return None
        drawn = reader.progress()
        if drawn is not None and drawn.cache_reused_animations:
            log.write(f"\nReused {drawn.cache_reused_animations}/{drawn.total_animations or drawn.completed_animations} "
                      "cached animations.\n")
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
        shutil.copy2(candidates[0], run.output_path)
        with stage("artifact_verification", job_id=job_id, attempt=attempt):
            limit = max(self.manager.timeout_seconds, math.ceil(finalize_seconds(plan.seconds)))
            if run.deadline is None:
                verification = rendering_pkg.verify_video(run.output_path, limit)
            else:
                remaining = _candidate_budget_remaining(run.deadline, limit)
                verification = rendering_pkg.verify_video(run.output_path, limit, deadline=time.monotonic() + remaining)
            verify_profile(verification, identity.render_profile)
        with stage("visual_evaluation", job_id=job_id, attempt=attempt) as observation:
            visual_report = self.manager._assess_output(
                run.output_path,
                verification,
                identity.ir_digest,
                identity.render_profile,
                timeout=_candidate_budget_remaining(run.deadline, 30),
            )
            observation.update(
                visual_status=visual_report.status,
                sampled_frames=len(visual_report.samples),
                finding_count=len(visual_report.findings) + visual_report.omitted_findings,
            )
        run.silent_video = candidates[0]
        return Finished(verification, visual_report)

    def _materialize_audio_clips(
        self,
        project_id: str | None,
        clips: list[AudioClip],
        dest_dir: Path,
    ) -> tuple[list[tuple[AudioClip, Path]], dict[str, str]]:
        """Compatibility delegate: audio materialization lives in the shared RenderFinalizer."""
        return self.manager.finalizer.materialize_audio(project_id, clips, dest_dir)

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
        # Reusing animations needs a folder that is kept between renders and checked by the launcher. In a new empty
        # folder Manim's own cache only costs time, and an animation that repeats would be missing from the trace.
        caching = [] if read_options(media_dir / OPTIONS_FILE).get("partialDirectory") else ["--disable_caching"]
        arguments = [*command[3:-2], *caching, *command[-2:]]
        without_capture = [*launcher_command, "", *arguments]
        if not ir_digest or not source.is_file() or "opengl" in command or "frames" in profile:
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
            return [*launcher_command, str(plan.resolve()), *arguments]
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
        if "frames" in profile:
            return VisualReport.not_run("Only a part of the scene was rendered. The checks need all of it.", ir_digest)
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
