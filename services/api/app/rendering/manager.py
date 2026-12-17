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
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..account_context import account_id
from ..account_quotas import admit_queued_render, ensure_render_storage, lock_account
from ..artifact_storage import ArtifactStore, create_artifact_store
from ..config import get_settings, parse_positive_int_env
from ..ir import AnimationSceneIR
from ..models import RenderJobRecord, RenderSubmissionRecord
from ..observability.logging import current_request_id
from ..proposal_runs import active_pipeline_render_owner, link_candidate_render
from ..render_cache import cache_lock
from ..render_identity import ArtifactManifest, VideoVerification, renderer_environment
from ..schemas import ActiveRenderStage, NodeGraph, SceneConfig, SourceMapEntry, TimelineEvent, ValidationIssue
from ..storage import data_root
from ..visual.contract import VisualReport
from .diagnostics import _source_map_adapter
from .dispatcher import RenderDispatcher
from .models import _EXECUTION_LOCK, JobStatus, RenderJob, RenderSubmission, _ActiveJob
from .preview import PreviewRenderer
from .repository import RenderRepository
from .runner import RenderExecutionRunner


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
        timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else parse_positive_int_env("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS", 240)
        )
        if max_workers < 1:
            raise ValueError("MANIM_STUDIO_RENDER_WORKERS must be at least 1.")
        if timeout_seconds < 1:
            raise ValueError("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS must be at least 1.")
        self.queue_mode = (queue_mode if queue_mode is not None else get_settings().render.queue_mode).lower()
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
        self.timeout_seconds = timeout_seconds
        self.artifact_store = artifact_store or create_artifact_store()
        self.lock = threading.RLock()
        self.preview_lock = threading.Lock()
        self.active: dict[str, _ActiveJob] = {}
        self._repo = RenderRepository(self)
        self._preview = PreviewRenderer(self)
        self._runner = RenderExecutionRunner(self)
        self._dispatcher = RenderDispatcher(self)

    def shutdown(self, wait: bool = False) -> None:
        """Detach active renders cleanly for restart recovery and shut down the local executor."""
        with self.lock:
            active_jobs = list(self.active.values())
            executor = self.executor
        for active in active_jobs:
            active.stopping.set()
            if active.process is not None:
                self._stop_supervised_render(active.process)
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=True)

    def reopen(self) -> None:
        """Recreate the local executor if previously shut down (e.g. across lifespan cycles)."""
        with self.lock:
            if self.queue_mode in {"local", "remote"} and (
                self.executor is None or getattr(self.executor, "_shutdown", False)
            ):
                self.executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="manim-render")

    def reconfigure_queue_mode(self, queue_mode: str) -> None:
        """Switch between local and remote rendering at runtime (local workspace mode only)."""
        normalized = queue_mode.lower()
        if normalized not in {"local", "remote"}:
            raise ValueError("Runtime queue_mode must be 'local' or 'remote'.")
        with self.lock:
            self.queue_mode = normalized
            if normalized == "remote":
                from ..remote_rendering import RemoteRenderRunner

                if self.remote is None:
                    self.remote = RemoteRenderRunner(self)
                self.max_workers = max(self.max_workers, 4)
            else:
                self.remote = None
            if self.executor is None or getattr(self.executor, "_shutdown", False):
                self.executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="manim-render")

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
    ) -> tuple[bytes, int]:
        return self._preview.preview_frame(
            code, time_seconds, ir_digest=ir_digest, compiler=compiler, profile=profile, source_map=source_map
        )

    def _render_preview_video(
        self,
        code: str,
        cached_video: Path,
        preview_root: Path,
        *,
        source_map: list[SourceMapEntry] | None = None,
        reuse_native: bool = True,
    ) -> None:
        self._preview.render_preview_video(code, cached_video, preview_root, source_map=source_map, reuse_native=reuse_native)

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
        return self._repo.set_status(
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

    def _begin_attempt(self, job_id: str) -> RenderJob | None:
        return self._repo.begin_attempt(job_id)

    def _publish_output(
        self,
        job_id: str,
        output_path: Path,
        manifest: ArtifactManifest,
        *,
        extra_metadata: dict[str, Any] | None = None,
    ) -> RenderJob | None:
        return self._repo.publish_output(job_id, output_path, manifest, extra_metadata=extra_metadata)

    def manifest(self, job_id: str) -> ArtifactManifest | None:
        return self._repo.manifest(job_id)

    def get(self, job_id: str) -> RenderJob | None:
        return self._read_job(job_id)

    def for_project(self, project_id: str) -> list[RenderJob]:
        return self._repo.for_project(project_id)

    def logs(self, job_id: str) -> str | None:
        return self._repo.logs(job_id)

    def artifact_location(self, job_id: str) -> str | None:
        return self._repo.artifact_location(job_id)

    def queued_ahead(self, job_id: str) -> int | None:
        return self._repo.queued_ahead(job_id)

    def cancel(self, job_id: str) -> RenderJob | None:
        return self._repo.cancel(job_id)

    def delete(self, job_id: str) -> bool:
        return self._repo.delete(job_id)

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
        renderer_backend: str = "cairo",
        audio_tracks: list[dict[str, Any]] | None = None,
    ) -> RenderJob:
        from .. import rendering as rendering_pkg

        if self.queue_mode == "worker":
            raise RuntimeError("RenderManager in worker mode cannot enqueue new jobs.")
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
        if audio_tracks:
            metadata["audioTracks"] = audio_tracks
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
        if self.queue_mode in {"local", "remote"}:
            self._submit_local(job.id)
        else:
            self._dispatch_celery(job.id)
        return job

    # Dispatch & execution delegation --------------------------------------------------------------------------------
    def _submit_local(self, job_id: str) -> None:
        self._dispatcher.submit_local(job_id)

    def _dispatch_celery(self, job_id: str) -> None:
        self._dispatcher.dispatch_celery(job_id)

    def recover_queued(self, stop: threading.Event | None = None) -> None:
        self._dispatcher.recover_queued(stop)

    def _recover_remote(self, active: tuple[str, ...], stop: threading.Event | None) -> None:
        self._dispatcher._recover_remote(active, stop)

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

        try:
            job_dir = self._job_dir(job_id)
            if self.remote is not None:
                with cache_lock(job_dir, _EXECUTION_LOCK, 0) as acquired:
                    if acquired:  # Another editor process may already follow this job.
                        self.remote.run(job_id, active)
                return
            with rendering_pkg.session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None or record.status not in {"queued", "running"} or record.cancel_requested:
                    return
                quality = record.quality
            if not (job_dir / "scene.py").is_file():
                self._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.")
                return
            with cache_lock(job_dir, _EXECUTION_LOCK, 0) as acquired:
                if acquired and self._native_is_idle(job_dir, 12):
                    self._run(job_id, quality, active)
        finally:
            with self.lock:
                if self.active.get(job_id) is active:
                    self.active.pop(job_id)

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
