"""Thin RenderManager facade coordinating repository, preview, execution runner, and dispatcher."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..account_context import account_id
from ..account_quotas import RenderAccountBusy, admit_queued_render, ensure_render_storage, lock_account
from ..artifact_storage import ArtifactStore, create_artifact_store
from ..audio_policy import AUDIO_RENDER_UNAVAILABLE, render_audio_blocked
from ..config import parse_positive_int_env, render_ceiling_seconds
from ..ir import AnimationSceneIR
from ..models import RenderJobRecord, RenderSubmissionRecord
from ..observability.logging import current_request_id
from ..proposal_runs import active_pipeline_render_owner, link_candidate_render
from ..remote_renderer import resolve_queue_mode
from ..render_cache import cache_lock
from ..render_identity import ArtifactManifest, VideoVerification, renderer_environment
from ..schemas import (
    ActiveRenderStage,
    NodeGraph,
    RenderRange,
    SceneConfig,
    SourceMapEntry,
    TimelineEvent,
    ValidationIssue,
)
from ..storage import data_root
from ..visual.contract import VisualReport
from .diagnostics import _source_map_adapter
from .dispatcher import RenderDispatcher
from .events import notify_render_changed
from .finalizer import AudioFinalizationError, RenderFinalizer
from .history import PAGE_SIZE, Boundary
from .models import _EXECUTION_LOCK, JobStatus, RenderJob, RenderSubmission, _ActiveJob
from .preview import PreviewRenderer
from .recovery_wakeup import RecoveryWakeup
from .repository import RenderRepository
from .runner import RenderExecutionRunner
from .warm_pool import WarmPool

if TYPE_CHECKING:
    from .preview_sections import PreviewSectionPlan

ExecutionTarget = str  # "local" | "remote" | "celery"; persisted per job as request_data["executionTarget"]


class RenderManager:
    """Render queue facade; executes compiler-generated source in a bounded child process or worker."""

    def __init__(
        self,
        max_workers: int | None = None,
        timeout_seconds: int | None = None,
        queue_mode: str | None = None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        max_workers = (
            max_workers
            if max_workers is not None
            else parse_positive_int_env("MANIM_STUDIO_RENDER_WORKERS", 1)
        )
        fixed_limit = timeout_seconds is not None
        timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else parse_positive_int_env("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS", 240)
        )
        if max_workers < 1:
            raise ValueError("MANIM_STUDIO_RENDER_WORKERS must be at least 1.")
        if timeout_seconds < 1:
            raise ValueError("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS must be at least 1.")
        self.queue_mode = (queue_mode if queue_mode is not None else resolve_queue_mode()).lower()
        if self.queue_mode not in {"local", "celery", "worker", "remote"}:
            raise ValueError("MANIM_STUDIO_RENDER_QUEUE must be 'local', 'celery' or 'remote'.")
        if self.queue_mode == "remote":
            # Threads here only follow jobs on the private renderer over HTTP; Manim never runs on this machine.
            from ..remote_rendering import RemoteRenderRunner

            max_workers = max(max_workers, 4)
            self.remote: RemoteRenderRunner | None = RemoteRenderRunner(self)
        else:
            self.remote = None
        self.executor = (
            ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="manim-render")
            if self.queue_mode in {"local", "remote"}
            else None
        )
        self.max_workers = max_workers
        self.recovery_wakeup = RecoveryWakeup()
        self.timeout_seconds = timeout_seconds
        # A render that keeps drawing frames may go on past timeout_seconds, up to this. An explicit limit is exact.
        self.ceiling_seconds = timeout_seconds if fixed_limit else render_ceiling_seconds(self.queue_mode, timeout_seconds)
        self.artifact_store = artifact_store or create_artifact_store()
        self.lock = threading.RLock()
        self.preview_lock = threading.Lock()
        self.active: dict[str, _ActiveJob] = {}
        self._warm_pool = WarmPool(lambda: self.queue_mode)
        self._repo = RenderRepository(self)
        self._preview = PreviewRenderer(self)
        self._runner = RenderExecutionRunner(self)
        self._dispatcher = RenderDispatcher(self)
        self.finalizer = RenderFinalizer(self)

    def shutdown(self, wait: bool = False) -> None:
        """Detach active renders cleanly for restart recovery and shut down the local executor."""
        with self.lock:
            active_jobs = list(self.active.values())
            executor = self.executor
        for active in active_jobs:
            active.stopping.set()
        self._warm_pool.close()
        for active in active_jobs:
            if active.process is not None:
                self._stop_supervised_render(active.process)
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=True)

    def reopen(self) -> None:
        """Recreate the local executor if previously shut down (e.g. across lifespan cycles)."""
        self._warm_pool.reopen()
        with self.lock:
            if self.queue_mode in {"local", "remote"} and (
                self.executor is None or getattr(self.executor, "_shutdown", False)
            ):
                self.executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="manim-render")

    def reconfigure_queue_mode(self, queue_mode: str) -> None:
        """Switch between local and remote rendering at runtime (local workspace mode only).

        Each job keeps the execution target it was created with, so jobs already queued or running are never silently
        redirected: the remote follower stays available to drain remote jobs, and a resized executor lets the previous
        one finish its in-flight and queued work before its threads exit.
        """
        normalized = queue_mode.lower()
        if normalized not in {"local", "remote"}:
            raise ValueError("Runtime queue_mode must be 'local' or 'remote'.")
        retired: ThreadPoolExecutor | None = None
        with self.lock:
            if self.queue_mode not in {"local", "remote"}:
                # Explicit Celery/worker deployments keep the queue they were started with.
                return
            self.queue_mode = normalized
            desired_workers = self.max_workers
            if normalized == "remote":
                self._ensure_remote_runner()
                desired_workers = max(self.max_workers, 4)
            executor = self.executor
            unusable = executor is None or getattr(executor, "_shutdown", False)
            if unusable or desired_workers != self.max_workers:
                self.max_workers = desired_workers
                self.executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="manim-render")
                retired = None if unusable else executor
        if retired is not None:
            retired.shutdown(wait=False, cancel_futures=False)

    def _ensure_remote_runner(self):
        """The remote follower, created on demand so remote-pinned jobs can always be followed and drained."""
        with self.lock:
            if self.remote is None:
                from ..remote_rendering import RemoteRenderRunner

                self.remote = RemoteRenderRunner(self)
            return self.remote

    def _execution_target(self) -> ExecutionTarget:
        if self.queue_mode == "remote":
            return "remote"
        if self.queue_mode in {"celery", "worker"}:
            return "celery"
        return "local"

    @property
    def root(self) -> Path:
        path = data_root() / "renders"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _job_dir(self, job_id: str) -> Path:
        return self.root / job_id

    # Preview delegation ---------------------------------------------------------------------------------------------
    def preview_frame(
        self,
        code: str,
        time_seconds: float,
        *,
        ir_digest: str | None = None,
        compiler: str | None = None,
        profile: dict[str, Any] | None = None,
        source_map: list[SourceMapEntry] | None = None,
        renderer_backend: str = "cairo",
        formulas: str = "latex",
        section_scope: tuple[str, str] | None = None,
        compiled_source_hash: str | None = None,
    ) -> tuple[bytes, int]:
        section_options = {"section_scope": section_scope} if section_scope is not None else {}
        warm_options = {"compiled_source_hash": compiled_source_hash} if compiled_source_hash is not None else {}
        with self._warm_pool.foreground():
            return self._preview.preview_frame(
                code,
                time_seconds,
                ir_digest=ir_digest,
                compiler=compiler,
                profile=profile,
                source_map=source_map,
                renderer=renderer_backend,
                formulas=formulas,
                **section_options,
                **warm_options,
            )

    def _render_preview_video(
        self,
        code: str,
        cached_video: Path,
        preview_root: Path,
        *,
        source_map: list[SourceMapEntry] | None = None,
        reuse_native: bool = True,
        renderer: str = "cairo",
        section_plan: PreviewSectionPlan | None = None,
        warm_key: str | None = None,
        compiled_source_hash: str | None = None,
    ) -> None:
        backend_options = {"renderer": renderer} if renderer != "cairo" else {}
        section_options = {"section_plan": section_plan} if section_plan is not None else {}
        warm_options = {"warm_key": warm_key, "compiled_source_hash": compiled_source_hash} if warm_key else {}
        self._preview.render_preview_video(
            code, cached_video, preview_root, source_map=source_map, reuse_native=reuse_native,
            **backend_options, **section_options, **warm_options,
        )

    def _extract_preview_frame(self, video: Path, time_seconds: float, *, frame_rate: int = 30) -> bytes:
        return self._preview.extract_preview_frame(video, time_seconds, frame_rate=frame_rate)

    # Repository delegation ------------------------------------------------------------------------------------------
    @staticmethod
    def _job_from_record(record: RenderJobRecord) -> RenderJob:
        return RenderRepository.job_from_record(record)

    def replay_submission(self, submission: RenderSubmission) -> RenderJob | None:
        return self._repo.replay_submission(submission)

    def _replay(self, session: Session, submission: RenderSubmission) -> RenderJob | None:
        return self._repo.replay(session, submission)

    def _read_job(self, job_id: str) -> RenderJob | None:
        return self._repo.read_job(job_id)

    def _cancel_requested(self, job_id: str) -> bool:
        return self._repo.cancel_requested(job_id)

    def _set_status(
        self,
        job_id: str,
        status: JobStatus,
        message: str | None = None,
        *,
        diagnostics: list[ValidationIssue] | None = None,
        only_queued: bool = False,
        manifest: ArtifactManifest | None = None,
        stage: ActiveRenderStage | None = None,
        extra_metadata: dict[str, Any] | None = None,
        transaction: Session | None = None,
    ) -> RenderJob | None:
        job = self._repo.set_status(
            job_id,
            status,
            message,
            diagnostics=diagnostics,
            only_queued=only_queued,
            manifest=manifest,
            stage=stage,
            extra_metadata=extra_metadata,
            transaction=transaction,
        )
        if transaction is None:
            notify_render_changed(job_id)
        return job

    def _begin_attempt(self, job_id: str) -> RenderJob | None:
        job = self._repo.begin_attempt(job_id)
        notify_render_changed(job_id)
        return job

    def _publish_output(
        self,
        job_id: str,
        output_path: Path,
        manifest: ArtifactManifest,
        *,
        extra_metadata: dict[str, Any] | None = None,
        subtitles: dict[str, Path] | None = None,
    ) -> RenderJob | None:
        job = self._repo.publish_output(
            job_id, output_path, manifest, extra_metadata=extra_metadata, subtitles=subtitles
        )
        notify_render_changed(job_id)  # Only after the surrounding publish transaction committed.
        return job

    def subtitle_location(self, job_id: str, ext: str) -> str | None:
        return self._repo.subtitle_location(job_id, ext)

    def manifest(self, job_id: str) -> ArtifactManifest | None:
        return self._repo.manifest(job_id)

    def get(self, job_id: str) -> RenderJob | None:
        return self._read_job(job_id)

    def for_project(self, project_id: str, *, limit: int = PAGE_SIZE, before: Boundary | None = None) -> list[RenderJob]:
        return self._repo.for_project(project_id, limit=limit, before=before)

    def logs(self, job_id: str) -> str | None:
        return self._repo.logs(job_id)

    def artifact_location(self, job_id: str) -> str | None:
        return self._repo.artifact_location(job_id)

    def queued_ahead(self, job_id: str) -> int | None:
        return self._repo.queued_ahead(job_id)

    def cancel(self, job_id: str) -> RenderJob | None:
        job = self._repo.cancel(job_id)
        if job is not None:
            notify_render_changed(job_id)
        return job

    def delete(self, job_id: str) -> bool:
        deleted = self._repo.delete(job_id)
        if deleted:
            notify_render_changed(job_id)
        return deleted

    # Job creation ---------------------------------------------------------------------------------------------------
    def create(
        self,
        graph: NodeGraph,
        timeline: list[TimelineEvent],
        scene: SceneConfig,
        code: str,
        project_id: str | None = None,
        scene_id: str | None = None,
        revision: str | None = None,
        scene_name: str | None = None,
        *,
        source_map: list[SourceMapEntry] | None = None,
        ir_digest: str | None = None,
        compiler: str | None = None,
        profile: dict[str, Any] | None = None,
        scene_ir: AnimationSceneIR | None = None,
        submission: RenderSubmission | None = None,
        proposal_run_id: str | None = None,
        pipeline_run_id: str | None = None,
        production_export: bool = False,
        compiled_source_hash: str | None = None,
        renderer_backend: str = "cairo",
        formulas: str = "latex",
        audio_tracks: list[dict[str, Any]] | None = None,
        force_rerender: bool = False,
        render_range: RenderRange | None = None,
    ) -> RenderJob:
        from .. import rendering as rendering_pkg

        if self.queue_mode == "worker":
            raise RuntimeError("RenderManager in worker mode cannot enqueue new jobs.")
        if render_audio_blocked(audio_tracks, project_ids=(project_id,)):
            raise AudioFinalizationError(AUDIO_RENDER_UNAVAILABLE)
        now = datetime.now(UTC)
        job = RenderJob(
            id=str(rendering_pkg.uuid4()),
            status="queued",
            created_at=now,
            updated_at=now,
            project_id=project_id,
            scene_id=scene_id,
            revision=revision,
            scene_name=scene_name,
            renderer_backend=renderer_backend or "cairo",
            formulas="builtin" if formulas == "builtin" else None,
            render_range=render_range,
        )
        job_dir = self._job_dir(job.id)
        logs = job_dir / "render.log"
        if scene_ir is not None:
            ir_digest = ir_digest or scene_ir.digest()
        snapshot = {
            "graph": graph.model_dump(by_alias=True),
            "timeline": [event.model_dump(by_alias=True) for event in timeline],
            "scene": scene.model_dump(by_alias=True),
            "sceneId": scene_id,
            "projectId": project_id,
            "revision": revision,
            "sceneName": scene_name,
        }
        metadata: dict[str, Any] = {
            **snapshot,
            "irDigest": ir_digest,
            "compilerVersion": compiler,
            "renderProfile": profile or scene.model_dump(by_alias=True),
        }
        if compiled_source_hash is not None:
            metadata["compiledSourceHash"] = compiled_source_hash
        if req_id := current_request_id():
            metadata["requestId"] = req_id
        if scene_ir is not None and scene_ir.project_id != project_id:
            metadata["irProjectId"] = scene_ir.project_id
        if pipeline_run_id is not None:
            metadata["pipelineRunId"] = pipeline_run_id
        if production_export:
            metadata["productionExport"] = True
        if renderer_backend and renderer_backend != "cairo":
            metadata["rendererBackend"] = renderer_backend
        if formulas != "latex":
            metadata["formulas"] = formulas
        if render_range is not None:
            metadata["renderRange"] = render_range.model_dump()
            # Part of the profile, so no cache, manifest or remote renderer takes the part for the whole scene.
            fps = metadata["renderProfile"]["frameRate"]
            metadata["renderProfile"] = {**metadata["renderProfile"], "frames": [round(render_range.start * fps),
                                                                                round(render_range.end * fps)]}
        if audio_tracks:
            metadata["audioTracks"] = audio_tracks
        if force_rerender:
            metadata["forceRerender"] = True
        target = self._execution_target()
        metadata["executionTarget"] = target
        if proposal_run_id is not None:
            budget = int(os.environ.get("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS", "240"))
            if not 1 <= budget <= 86400:
                raise ValueError("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS must be between 1 and 86400.")
            metadata["renderBudgetSeconds"] = budget
            job.budget_seconds = budget
        created_dir = False
        try:
            with rendering_pkg.session_scope() as session:
                if owner := account_id.get():
                    lock_account(session, owner)
                    if submission is not None:
                        replayed = self._replay(session, submission)
                        if replayed is not None:
                            return replayed
                    admit_queued_render(session, owner)
                    ensure_render_storage(session, owner)
                if pipeline_run_id is not None:
                    active_pipeline_render_owner(session, pipeline_run_id)
                session.add(
                    RenderJobRecord(
                        id=job.id,
                        project_id=project_id,
                        status=job.status,
                        quality=metadata["renderProfile"].get("quality", scene.quality),
                        created_at=now,
                        updated_at=now,
                        request_data=metadata,
                        cancel_requested=False,
                        logs_path=str(logs),
                    )
                )
                session.flush()
                if submission is not None:
                    session.add(
                        RenderSubmissionRecord(
                            key_hash=submission.key_hash,
                            request_hash=submission.request_hash,
                            job_id=job.id,
                        )
                    )
                    session.flush()
                if proposal_run_id is not None:
                    link_candidate_render(session, proposal_run_id, job.id)
                created_dir = not job_dir.exists()
                job_dir.mkdir(exist_ok=True)
                (job_dir / "scene.py").write_text(code, encoding="utf-8")
                if scene_ir is not None:
                    rendering_pkg.atomic_json(job_dir / "scene.ir.json", scene_ir.canonical_bytes())
                if source_map:
                    (job_dir / "source-map.json").write_bytes(_source_map_adapter.dump_json(source_map, by_alias=True))
                (job_dir / "request.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
                logs.write_text("Queued for rendering.\n", encoding="utf-8")
        except IntegrityError:
            if created_dir and job_dir.exists() and not job_dir.is_symlink():
                shutil.rmtree(job_dir, ignore_errors=True)
            if submission is not None:
                replayed = self.replay_submission(submission)
                if replayed is not None:
                    return replayed
            raise
        except Exception:
            if created_dir and job_dir.exists() and not job_dir.is_symlink():
                shutil.rmtree(job_dir, ignore_errors=True)
            raise
        notify_render_changed(job.id)
        try:
            if target in {"local", "remote"}:
                self._submit_local(job.id)
            else:
                self._dispatch_celery(job.id)
        finally:
            # The row and source files are durable. Keep direct dispatch first; a missed dispatch
            # also wakes recovery, whereas replay and rolled-back submissions never do.
            self.recovery_wakeup.notify()
        return job

    # Dispatch & execution delegation --------------------------------------------------------------------------------
    def _submit_local(self, job_id: str) -> None:
        self._dispatcher.submit_local(job_id)

    def _dispatch_celery(self, job_id: str) -> bool:
        return self._dispatcher.dispatch_celery(job_id)

    def recover_queued(self, stop: threading.Event | None = None) -> None:
        self._dispatcher.recover_queued(stop)

    def _recover_remote(self, active: tuple[str, ...], stop: threading.Event | None, *,
                        cancellations_only: bool = False) -> None:
        self._dispatcher._recover_remote(active, stop, cancellations_only=cancellations_only)

    def _recover_running(self, active: tuple[str, ...], slots: int, stop: threading.Event | None) -> None:
        self._dispatcher._recover_running(active, slots, stop)

    def _requeue_interrupted(self, job_id: str) -> None:
        self._dispatcher._requeue_interrupted(job_id)

    def recover_until_stopped(self, stop: threading.Event) -> None:
        self._dispatcher.recover_until_stopped(stop)

    @staticmethod
    def _native_is_idle(job_dir: Path, timeout: float = 0) -> bool:
        return RenderDispatcher.native_is_idle(job_dir, timeout)

    def run_queued(self, job_id: str) -> RenderJob | None:
        self._execute(job_id, _ActiveJob())
        return self.get(job_id)

    def _execute(self, job_id: str, active: _ActiveJob) -> None:
        from .. import rendering as rendering_pkg

        attempted = False
        try:
            job_dir = self._job_dir(job_id)
            with rendering_pkg.session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return
                target = (record.request_data or {}).get("executionTarget")
                if target is None and (record.request_data or {}).get("remoteCancelPending"):
                    target = "remote"
                status, cancel_requested, quality = record.status, record.cancel_requested, record.quality
            if target is None:  # Jobs queued before targets were recorded follow the current queue mode.
                target = "remote" if self.queue_mode == "remote" else "local"
            if target == "remote":
                # The remote follower also finishes forwarding cancellations, so cancelled jobs reach it too.
                runner = self._ensure_remote_runner()
                with cache_lock(job_dir, _EXECUTION_LOCK, 0) as acquired:
                    if acquired:  # Another editor process may already follow this job.
                        attempted = True
                        runner.run(job_id, active)
                return
            if status not in {"queued", "running"} or cancel_requested:
                return
            if not (job_dir / "scene.py").is_file():
                attempted = True
                self._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.")
                return
            with cache_lock(job_dir, _EXECUTION_LOCK, 0) as acquired:
                if acquired and self._native_is_idle(job_dir, 12):
                    attempted = True
                    self._run(job_id, quality, active)
        except RenderAccountBusy:
            if self.queue_mode == "worker":
                raise  # Celery owns the worker retry deadline.
            self.recovery_wakeup.defer_job(job_id, 5)
        except Exception:
            if self.queue_mode != "worker":
                self.recovery_wakeup.defer_job(job_id, 5)
            raise
        finally:
            with self.lock:
                released = self.active.get(job_id) is active
                if released:
                    self.active.pop(job_id)
            # Refill a freed slot without spinning on jobs still leased by another process.
            if released and attempted:
                self.recovery_wakeup.notify()

    def _run(self, job_id: str, quality: str, active: _ActiveJob) -> None:
        self._runner.run(job_id, quality, active)

    @staticmethod
    def _remove_earlier_attempts(job_dir: Path, current: Path) -> None:
        RenderExecutionRunner.remove_earlier_attempts(job_dir, current)

    def _sandbox_command(self, source: Path, media: Path, quality: str, *, timeout: float | None = None) -> list[str]:
        return self._runner.sandbox_command(source, media, quality, timeout=timeout)

    def _frame_capture_command(
        self, command: list[str], job_dir: Path, media_dir: Path, ir_digest: str | None, profile: dict[str, Any]
    ) -> list[str]:
        return self._runner.frame_capture_command(command, job_dir, media_dir, ir_digest, profile)

    def _assess_output(
        self, video: Path, verification: VideoVerification, ir_digest: str | None, profile: dict[str, Any], *, timeout: float
    ) -> VisualReport:
        return self._runner.assess_output(video, verification, ir_digest, profile, timeout=timeout)

    @staticmethod
    def _stop_supervised_render(process: subprocess.Popen[str]) -> None:
        RenderExecutionRunner.stop_supervised_render(process)

    @staticmethod
    def _terminate_process(process: subprocess.Popen[str]) -> None:
        RenderExecutionRunner.terminate_process(process)

    @staticmethod
    def _renderer_environment() -> dict[str, str]:
        return renderer_environment()
