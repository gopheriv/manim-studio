from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .account_context import account_id, hosted_mode
from .account_quotas import (
    RenderAccountBusy,
    admit_queued_render,
    ensure_render_storage,
    ensure_storage_space,
    lock_account,
    preview_slot,
    release_render_slot,
    reserve_render_slot,
)
from .artifact_storage import ArtifactStore, create_artifact_store
from .compiler import _var
from .db import session_scope
from .engine import get_engine
from .ir import AnimationSceneIR
from .models import RenderJobRecord, RenderSubmissionRecord
from .proposal_runs import active_pipeline_render_owner, link_candidate_render
from .render_cache import atomic_json, cache_lock, cached_artifact, prune_cache
from .render_identity import (
    ArtifactManifest,
    VideoVerification,
    capture_environment,
    render_identity,
    renderer_environment,
    verify_profile,
    verify_video,
)
from .schemas import (
    ActiveRenderStage,
    NodeGraph,
    RenderJobResponse,
    RenderRequest,
    RenderStage,
    SceneConfig,
    SourceMapEntry,
    TimelineEvent,
    ValidationIssue,
)
from .storage import data_root
from .telemetry import elapsed_ms, stage
from .telemetry import record as record_telemetry
from .visual.contract import VisualReport, VisualStatus

JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
_source_map_adapter = TypeAdapter(list[SourceMapEntry])
_logger = logging.getLogger(__name__)
# sandbox_transport.BUSY: the broker had no free slot. Not imported: that module needs Unix sockets.
SANDBOX_BUSY = 75
_DISPATCH_LOCK = hashlib.sha256(b"render-dispatch").hexdigest()
_EXECUTION_LOCK = hashlib.sha256(b"render-execution").hexdigest()
_NATIVE_LOCK = hashlib.sha256(b"render-native-process").hexdigest()
_MAX_DISPATCH_ATTEMPTS = 5
_MAX_RENDER_ATTEMPTS = 2
_INTERRUPTION_LIMIT_MESSAGE = "The render was interrupted again. Start a new render to try again."
_CANDIDATE_BUDGET_MESSAGE = "The candidate render used its time budget."


class CandidateRenderBudgetExceeded(TimeoutError):
    pass


def _candidate_budget_remaining(deadline: datetime | None, default: float) -> float:
    if deadline is None:
        return default
    remaining = (deadline - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        raise CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
    return min(remaining, default)


def _candidate_budget_issue() -> ValidationIssue:
    return ValidationIssue(code="render.budget_exhausted", message=_CANDIDATE_BUDGET_MESSAGE)


def _record_sandbox_memory(job_id: str, attempt: int, media_dir: Path) -> None:
    """Log the render sandbox's memory peak per phase (sandbox_transport.MemoryProfile) next to the attempt, so an
    operator can see how close a render came to the 2 GiB limit and in which phase."""
    try:
        profile = json.loads((media_dir / "render-memory.json").read_bytes())
        phases = profile["phases"]
        fields = {f"{phase}_peak_bytes": phases.get(phase) for phase in ("rendering", "encoding", "collecting")}
        fields.update(limit_bytes=profile["limitBytes"], peak_bytes=profile["peakBytes"], oom_kills=profile["oomKills"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return  # Local renders have no sandbox; an older sandbox image sends no profile.
    if all(value is None or type(value) is int for value in fields.values()):
        record_telemetry("render_memory", job_id=job_id, attempt=attempt, **fields)


def _runtime_diagnostics(job_dir: Path, log_path: Path) -> list[ValidationIssue]:
    source_map_path = job_dir / "source-map.json"
    if not source_map_path.is_file():
        return []
    try:
        source_map = _source_map_adapter.validate_json(source_map_path.read_bytes())
        with log_path.open("rb") as log:
            log.seek(-min(log_path.stat().st_size, 128 * 1024), os.SEEK_END)
            tail = log.read().decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return []
    # Rich may abbreviate the start of the path. The UUID suffix distinguishes
    # the generated file from Manim's own scene/scene.py frames.
    source = re.escape(job_dir.name.rsplit("-", 1)[-1]) + r"[/\\]scene\.py"
    # Rich draws the traceback in a fixed-width box and wraps a long path onto the next box line, which can split
    # the UUID suffix ("...-af60-c" / "755ca434bf6\scene.py:13 in"). Join box lines before searching for frames;
    # a fold at the space before "in" loses that space, so it is optional.
    unboxed = re.sub(r"[ \t]*[│|][ \t]*\r?\n[ \t]*[│|][ \t]?", "", tail)
    frames = re.findall(
        rf'^\s*File "[^"\n]*{source}", line (\d+)|{source}:(\d+)\s*in\b',
        unboxed, re.MULTILINE,
    )
    exceptions = re.findall(r"^([A-Za-z_]\w*(?:Error|Exception)):", tail, re.MULTILINE)
    description = exceptions[-1] if exceptions else "an error"
    for plain_line, rich_line in reversed(frames):
        line = int(plain_line or rich_line)
        matches = [entry for entry in source_map if entry.start_line <= line <= entry.end_line]
        if matches:
            return [
                ValidationIssue(
                    code="render.runtime", message=f"Manim reported {description} at generated line {line}.",
                    nodeId=entry.node_id, projectId=entry.project_id, sceneId=entry.scene_id, eventId=entry.event_id,
                    sourceLine=line, operation=entry.operation, parameters=entry.parameters,
                    resolution="Check this block's parameters and connections, then render again.",
                )
                for entry in matches
            ]
    return []


class RenderJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    status: JobStatus
    stage: RenderStage = "queued"
    attempt: int | None = None
    created_at: datetime
    updated_at: datetime
    message: str | None = None
    project_id: str | None = None
    scene_id: str | None = None
    revision: str | None = None
    scene_name: str | None = None
    diagnostics: list[ValidationIssue] = Field(default_factory=list)
    has_manifest: bool = False
    visual_status: VisualStatus | None = None
    visual_finding_count: int = 0
    budget_seconds: int | None = None
    budget_deadline: datetime | None = None


class _ActiveJob:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.cancelled = threading.Event()
        self.future: Future[None] | None = None


class RenderQueueUnavailable(RuntimeError):
    pass


class RenderStillActive(RuntimeError):
    """A queued or running render cannot be deleted until it is cancelled and has stopped."""


class RenderSubmissionConflict(ValueError):
    pass


@dataclass(frozen=True)
class RenderSubmission:
    key_hash: str
    request_hash: str

    @classmethod
    def from_request(cls, key: str, request: RenderRequest, project_id: str | None) -> RenderSubmission:
        payload = request.model_dump(mode="json", by_alias=True,
                                     exclude={"approved_run_id"} if request.approved_run_id is None else set())
        payload["projectId"] = project_id
        for event, snapshot in zip(request.timeline, payload["timeline"], strict=True):
            # Omitted timeline IDs are generated independently on each request.
            if "id" not in event.model_fields_set:
                snapshot.pop("id")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        owner = account_id.get()
        scoped_key = f"{owner}:{key}" if owner is not None else key
        return cls(hashlib.sha256(scoped_key.encode()).hexdigest(), hashlib.sha256(canonical.encode()).hexdigest())


def sandbox_required() -> bool:
    """Run Manim only inside the disposable render sandbox: always when hosted, and on a private renderer that sets
    MANIM_STUDIO_RENDER_SANDBOX=required."""
    return hosted_mode() or os.environ.get("MANIM_STUDIO_RENDER_SANDBOX", "").strip().lower() in {"required", "1", "true"}


class PreviewRenderFailed(RuntimeError):
    def __init__(self, message: str, diagnostics: list[ValidationIssue]) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


class RenderManager:
    """Local render queue; it executes compiler-generated source in a bounded child process."""

    def __init__(self, max_workers: int | None = None, timeout_seconds: int | None = None,
                 queue_mode: str | None = None, artifact_store: ArtifactStore | None = None) -> None:
        max_workers = max_workers or int(os.environ.get("MANIM_STUDIO_RENDER_WORKERS", "1"))
        timeout_seconds = timeout_seconds or int(os.environ.get("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS", "240"))
        self.queue_mode = (queue_mode or os.environ.get("MANIM_STUDIO_RENDER_QUEUE", "local")).lower()
        if self.queue_mode not in {"local", "celery", "worker", "remote"}:
            raise ValueError("MANIM_STUDIO_RENDER_QUEUE must be 'local', 'celery' or 'remote'.")
        if self.queue_mode == "remote":
            # Threads here only follow jobs on the private renderer over HTTP; Manim never runs on this machine.
            from .remote_rendering import RemoteRenderRunner

            max_workers = max(max_workers, 4)
            self.remote: RemoteRenderRunner | None = RemoteRenderRunner(self)
        else:
            self.remote = None
        self.executor = (ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="manim-render")
                         if self.queue_mode in {"local", "remote"} else None)
        self.max_workers = max_workers
        self.timeout_seconds = timeout_seconds
        self.artifact_store = artifact_store or create_artifact_store()
        self.lock = threading.RLock()
        self.preview_lock = threading.Lock()
        self.active: dict[str, _ActiveJob] = {}

    @property
    def root(self) -> Path:
        path = data_root() / "renders"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _job_dir(self, job_id: str) -> Path:
        return self.root / job_id

    def preview_frame(self, code: str, time_seconds: float, *, ir_digest: str | None = None,
                      compiler: str | None = None, profile: dict[str, Any] | None = None,
                      source_map: list[SourceMapEntry] | None = None) -> tuple[bytes, int]:
        """Render one cached low-quality scene and extract a still frame at the requested time."""
        started = time.monotonic()
        preview_root = data_root() / "previews"
        if owner := account_id.get():
            preview_root /= owner
        preview_root.mkdir(parents=True, exist_ok=True)
        with stage("preview_dependencies"):
            identity = render_identity(code, ir_digest=ir_digest, compiler=compiler, profile=profile)
        key = identity.cache_key()
        entry = preview_root / key
        with preview_slot(self.timeout_seconds), self.preview_lock:
            with cache_lock(preview_root, key, self.timeout_seconds) as acquired:
                if not acquired:
                    raise TimeoutError("The native preview cache is busy. Try the frame again.")
                with stage("preview_cache_lookup"):
                    video = cached_artifact(entry, identity)
                record_telemetry("preview_cache", hit=video is not None)
                if video is None:
                    entry.mkdir(parents=True, exist_ok=True)
                    video = entry / f"output-{uuid4().hex}.mp4"
                    started_at = datetime.now(UTC)
                    with stage("preview_native_render"):
                        self._render_preview_video(code, video, entry, source_map=source_map,
                                                   reuse_native=identity.environment.cacheable)
                    verification = verify_video(video, self.timeout_seconds)
                    verify_profile(verification, identity.render_profile)
                    environment_after = capture_environment(code)
                    manifest = ArtifactManifest(
                        identity=identity, startedAt=started_at, completedAt=datetime.now(UTC),
                        artifact=video.name, verification=verification,
                        environmentStable=environment_after == identity.environment,
                        diagnostics=identity.environment.findings + environment_after.findings,
                    )
                    atomic_json(entry / "manifest.json", manifest.model_dump_json(by_alias=True, indent=2).encode())
                    for previous in entry.glob("output-*.mp4"):
                        if previous != video:
                            previous.unlink(missing_ok=True)
                os.utime(entry, None)
                frame_rate = identity.render_profile.get("frameRate", 30)
                # Keep the per-key lock while FFmpeg reads the verified video so
                # another process cannot prune or replace it during extraction.
                with stage("preview_frame_extraction"):
                    image = self._extract_preview_frame(video, max(0.0, time_seconds), frame_rate=frame_rate)
            prune_cache(preview_root, entry)
        return image, round((time.monotonic() - started) * 1000)

    def _render_preview_video(self, code: str, cached_video: Path, preview_root: Path, *,
                              source_map: list[SourceMapEntry] | None = None, reuse_native: bool = True) -> None:
        # A content-addressed working directory lets Manim reuse its own
        # completed play calls after an interrupted render of this exact scene.
        if self.queue_mode == "remote":
            raise RuntimeError("Still frames render on the private renderer in remote mode.")
        isolated = sandbox_required()
        job_dir = preview_root / ("native" if reuse_native and not isolated else f"native-{uuid4().hex}")
        job_dir.mkdir(parents=True, exist_ok=True)
        if source_map:
            (job_dir / "source-map.json").write_bytes(_source_map_adapter.dump_json(source_map, by_alias=True))
        try:
            source = job_dir / "scene.py"
            source.write_text(code, encoding="utf-8")
            media_dir = job_dir / "media"
            command = get_engine().render_command(source, media_dir, "preview")
            if isolated:
                media_dir.mkdir()
                command = self._sandbox_command(source, media_dir, "preview")
            log_path = job_dir / "render.log"
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            started = time.monotonic()
            with log_path.open("w", encoding="utf-8", errors="replace") as log:
                log.write("Starting bounded ManimCE still-frame preview.\n")
                log.flush()
                process = subprocess.Popen(command, cwd=job_dir, env=self._renderer_environment(), stdout=log,
                    stderr=subprocess.STDOUT, text=True, creationflags=creationflags,
                    start_new_session=os.name != "nt")
                while process.poll() is None:
                    if time.monotonic() - started > self.timeout_seconds:
                        self._terminate_process(process)
                        raise TimeoutError(f"Preview render exceeded the {self.timeout_seconds}-second limit.")
                    try:
                        process.wait(timeout=0.25)
                    except subprocess.TimeoutExpired:
                        pass
                if process.returncode == SANDBOX_BUSY:
                    raise PreviewRenderFailed("The render service is busy. Try the preview again in a minute.", [])
                if process.returncode != 0:
                    detail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
                    raise PreviewRenderFailed(f"ManimCE exited with code {process.returncode}. {detail}",
                                              _runtime_diagnostics(job_dir, log_path))
            candidates = sorted(media_dir.rglob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
            candidates = [path for path in candidates if path.is_file() and path.stat().st_size > 1024
                          and "partial_movie_files" not in path.parts]
            if not candidates:
                raise RuntimeError("ManimCE finished without producing a preview MP4.")
            with candidates[0].open("rb") as artifact:
                if artifact.read(8)[4:8] != b"ftyp":
                    raise RuntimeError("ManimCE preview did not contain a valid MP4 file signature.")
            temporary_video = cached_video.with_suffix(".tmp.mp4")
            shutil.copy2(candidates[0], temporary_video)
            os.replace(temporary_video, cached_video)
        except BaseException:
            cached_video.unlink(missing_ok=True)
            raise
        finally:
            if (not reuse_native or isolated) and job_dir.parent.resolve() == preview_root.resolve() and not job_dir.is_symlink():
                shutil.rmtree(job_dir, ignore_errors=True)

    def _extract_preview_frame(self, video: Path, time_seconds: float, *, frame_rate: int = 30) -> bytes:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise FileNotFoundError("FFmpeg is required to extract a preview frame.")
        prefix = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        output = ["-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"]
        environment = self._renderer_environment()

        def extract(arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(prefix + arguments + output, capture_output=True,
                                  env=environment, timeout=self.timeout_seconds, check=False)

        try:
            # Input seeking skips to the preceding keyframe. Accurate seeking
            # then decodes and discards the remaining frames before this time.
            result = extract(["-ss", f"{time_seconds:.6f}", "-accurate_seek", "-i", str(video)])
            if result.returncode != 0:
                result = extract(["-i", str(video), "-ss", f"{time_seconds:.6f}"])
            if result.returncode == 0 and not result.stdout:
                # Include the last timestamp even at the 1 fps profile minimum.
                tail_seconds = max(.25, 2 / frame_rate)
                result = extract(["-sseof", f"{-tail_seconds:.6f}", "-i", str(video), "-vf", "reverse"])
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(f"Preview frame extraction exceeded the {self.timeout_seconds}-second limit.") from error
        if result.returncode != 0 or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            detail = result.stderr.decode("utf-8", errors="replace")[-1200:]
            raise RuntimeError(f"FFmpeg could not extract a frame at {time_seconds:.3f}s. {detail}")
        return result.stdout

    @staticmethod
    def _job_from_record(record: RenderJobRecord) -> RenderJob:
        metadata = record.request_data or {}
        visual = (metadata.get("manifest") or {}).get("visualReport") or {}
        stage = metadata.get("renderStage", "running") if record.status == "running" else (
            "completed" if record.status == "succeeded" else record.status)
        return RenderJob(
            id=record.id,
            status=record.status,
            stage=stage,
            attempt=metadata.get("renderAttempts"),
            created_at=record.created_at,
            updated_at=record.updated_at,
            message=record.message,
            project_id=record.project_id,
            scene_id=metadata.get("sceneId"),
            revision=metadata.get("revision"),
            scene_name=metadata.get("sceneName"),
            diagnostics=metadata.get("diagnostics", []),
            has_manifest=bool(metadata.get("manifest")),
            visual_status=visual.get("status"),
            visual_finding_count=len(visual.get("findings", ())) + visual.get("omittedFindings", 0),
            budget_seconds=metadata.get("renderBudgetSeconds"),
            budget_deadline=metadata.get("renderBudgetDeadline"),
        )

    def replay_submission(self, submission: RenderSubmission) -> RenderJob | None:
        with session_scope() as session:
            return self._replay(session, submission)

    def _replay(self, session, submission: RenderSubmission) -> RenderJob | None:
        row = session.execute(
            select(RenderSubmissionRecord.request_hash, RenderJobRecord)
            .join(RenderJobRecord, RenderJobRecord.id == RenderSubmissionRecord.job_id)
            .where(RenderSubmissionRecord.key_hash == submission.key_hash)
        ).one_or_none()
        if row is None:
            return None
        request_hash, job = row
        if request_hash != submission.request_hash:
            raise RenderSubmissionConflict("This Idempotency-Key was already used with a different render request.")
        return self._job_from_record(job)

    def _read_job(self, job_id: str) -> RenderJob | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            return self._job_from_record(record)

    def _cancel_requested(self, job_id: str) -> bool:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            return record is None or record.cancel_requested or record.status == "cancelled"

    def create(self, graph: NodeGraph, timeline: list[TimelineEvent], scene: SceneConfig,
               code: str, project_id: str | None = None, scene_id: str | None = None,
               revision: str | None = None, scene_name: str | None = None, *,
               source_map: list[SourceMapEntry] | None = None, ir_digest: str | None = None,
               compiler: str | None = None, profile: dict[str, Any] | None = None,
               scene_ir: AnimationSceneIR | None = None, submission: RenderSubmission | None = None,
               proposal_run_id: str | None = None, pipeline_run_id: str | None = None,
               production_export: bool = False) -> RenderJob:
        if self.queue_mode == "worker":
            raise RuntimeError("RenderManager in worker mode cannot enqueue new jobs.")
        now = datetime.now(UTC)
        job = RenderJob(id=str(uuid4()), status="queued", created_at=now, updated_at=now,
                        project_id=project_id, scene_id=scene_id, revision=revision, scene_name=scene_name)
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
        metadata = {**snapshot, "irDigest": ir_digest, "compilerVersion": compiler,
                    "renderProfile": profile or scene.model_dump(by_alias=True)}
        if scene_ir is not None and scene_ir.project_id != project_id:
            metadata["irProjectId"] = scene_ir.project_id
        if pipeline_run_id is not None:
            metadata["pipelineRunId"] = pipeline_run_id
        if production_export:
            metadata["productionExport"] = True
        if proposal_run_id is not None:
            budget = int(os.environ.get("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS", "240"))
            if not 1 <= budget <= 86400:
                raise ValueError("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS must be between 1 and 86400.")
            metadata["renderBudgetSeconds"] = budget
            job.budget_seconds = budget
        try:
            with session_scope() as session:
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
                session.add(RenderJobRecord(
                    id=job.id, project_id=project_id, status=job.status,
                    quality=metadata["renderProfile"].get("quality", scene.quality),
                    created_at=now, updated_at=now, request_data=metadata, cancel_requested=False,
                    logs_path=str(logs),
                ))
                session.flush()
                if submission is not None:
                    session.add(RenderSubmissionRecord(key_hash=submission.key_hash, request_hash=submission.request_hash, job_id=job.id))
                    session.flush()
                if proposal_run_id is not None:
                    link_candidate_render(session, proposal_run_id, job.id)
                job_dir.mkdir()
                (job_dir / "scene.py").write_text(code, encoding="utf-8")
                if scene_ir is not None:
                    atomic_json(job_dir / "scene.ir.json", scene_ir.canonical_bytes())
                if source_map:
                    (job_dir / "source-map.json").write_bytes(_source_map_adapter.dump_json(source_map, by_alias=True))
                (job_dir / "request.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
                logs.write_text("Queued for rendering.\n", encoding="utf-8")
        except IntegrityError:
            if submission is not None:
                replayed = self.replay_submission(submission)
                if replayed is not None:
                    return replayed
            raise
        if self.queue_mode in {"local", "remote"}:
            self._submit_local(job.id)
        else:
            self._dispatch_celery(job.id)
        return job

    def _submit_local(self, job_id: str) -> None:
        with self.lock:
            if job_id in self.active:
                return
            active = self.active[job_id] = _ActiveJob()
            assert self.executor is not None
            try:
                active.future = self.executor.submit(self._execute, job_id, active)
            except RuntimeError:
                self.active.pop(job_id, None)
                _logger.warning("Local render %s remains queued for recovery", job_id)

    def _dispatch_celery(self, job_id: str) -> None:
        from kombu.exceptions import OperationalError

        from .celery_app import celery_app

        job_dir = self._job_dir(job_id)
        with cache_lock(job_dir, _DISPATCH_LOCK, 0) as acquired:
            if not acquired:
                return
            with session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None or record.status != "queued" or record.cancel_requested:
                    return
                metadata = record.request_data
                if metadata.get("dispatchConfirmed"):
                    return
                attempts = metadata.get("dispatchAttempts", 0)
                now = datetime.now(UTC)
                updated_at = record.updated_at if record.updated_at.tzinfo else record.updated_at.replace(tzinfo=UTC)
                if attempts and now - updated_at < timedelta(seconds=2 ** attempts):
                    return
            try:
                with stage("broker_dispatch", job_id=job_id, attempt=attempts + 1):
                    celery_app.send_task("manim_studio.render_job", args=[job_id], task_id=job_id, retry=False)
            except (OperationalError, OSError):
                attempts += 1
                exhausted = attempts >= _MAX_DISPATCH_ATTEMPTS
                with session_scope() as session:
                    session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id,
                        RenderJobRecord.status == "queued", RenderJobRecord.cancel_requested.is_(False)).values(
                        request_data={**metadata, "dispatchAttempts": attempts}, updated_at=datetime.now(UTC),
                        status="failed" if exhausted else "queued", message=("The render queue could not be reached after several attempts."
                            if exhausted else "Waiting to reconnect to the render queue.")))
                return
            except Exception as error:
                self._set_status(job_id, "failed", "The render queue rejected the job.", only_queued=True)
                raise RenderQueueUnavailable("The render queue rejected the job. Check the worker configuration and try again.") from error
            with session_scope() as session:
                session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id,
                    RenderJobRecord.status == "queued", RenderJobRecord.cancel_requested.is_(False)).values(
                    task_id=job_id, request_data={**metadata, "dispatchConfirmed": True}))

    def recover_queued(self, stop: threading.Event | None = None) -> None:
        """Resume dispatch and restart abandoned executions."""
        if self.queue_mode == "worker":
            return
        with self.lock:
            active = tuple(self.active)
        if self.queue_mode == "remote":
            self._recover_remote(active, stop)
            return
        limit = self.max_workers - len(active) if self.queue_mode == "local" else 16
        if limit <= 0:
            return
        unconfirmed = (RenderJobRecord.task_id.is_(None) if self.queue_mode == "local"
                       else RenderJobRecord.request_data["dispatchConfirmed"].as_boolean().is_not(True))
        with session_scope() as session:
            jobs = session.scalars(select(RenderJobRecord.id).where(
                RenderJobRecord.status == "queued", RenderJobRecord.cancel_requested.is_(False),
                unconfirmed, RenderJobRecord.id.not_in(active),
            ).order_by(RenderJobRecord.updated_at, RenderJobRecord.id).limit(limit)).all()
        for job_id in jobs:
            if stop is not None and stop.is_set():
                return
            if self.queue_mode == "local":
                self._submit_local(job_id)
            elif not (self._job_dir(job_id) / "scene.py").is_file():
                self._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.", only_queued=True)
            else:
                try:
                    self._dispatch_celery(job_id)
                except RenderQueueUnavailable:
                    _logger.warning("Render queue rejected recovered job %s", job_id)
        remaining = limit - len(jobs) if self.queue_mode == "local" else limit
        if remaining > 0:
            self._recover_running(active, remaining, stop)

    def _recover_remote(self, active: tuple[str, ...], stop: threading.Event | None) -> None:
        """Follow queued and running remote jobs again after a restart, and finish forwarding cancellations."""
        slots = self.max_workers - len(active)
        if slots <= 0:
            return
        pending_cancel = RenderJobRecord.request_data["remoteCancelPending"].as_boolean().is_(True)
        with session_scope() as session:
            jobs = session.scalars(select(RenderJobRecord.id).where(
                RenderJobRecord.id.not_in(active),
                ((RenderJobRecord.status.in_(("queued", "running")) & RenderJobRecord.cancel_requested.is_(False))
                 | ((RenderJobRecord.status == "cancelled") & pending_cancel)),
            ).order_by(RenderJobRecord.updated_at, RenderJobRecord.id).limit(slots)).all()
        now = datetime.now(UTC).isoformat()
        for job_id in jobs:
            if stop is not None and stop.is_set():
                return
            job = self._read_job(job_id)
            if job is None:
                continue
            if job.status == "cancelled":
                with session_scope() as session:
                    record = session.get(RenderJobRecord, job_id)
                    retry_at = (record.request_data or {}).get("remoteCancelRetryAt") if record else None
                if retry_at and retry_at > now:
                    continue
            if not self._job_dir(job_id).is_dir():
                self._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.")
                continue
            self._submit_local(job_id)

    def _recover_running(self, active: tuple[str, ...], slots: int, stop: threading.Event | None) -> None:
        filters = [RenderJobRecord.status == "running", RenderJobRecord.cancel_requested.is_(False),
                   RenderJobRecord.id.not_in(active)]
        if self.queue_mode == "local":
            filters.append(RenderJobRecord.task_id.is_(None))
        with session_scope() as session:
            interrupted = session.scalars(select(RenderJobRecord.id).where(*filters)
                .order_by(RenderJobRecord.updated_at, RenderJobRecord.id)).all()
        for job_id in interrupted:
            if slots == 0 or (stop is not None and stop.is_set()):
                return
            job_dir = self._job_dir(job_id)
            if not job_dir.is_dir():
                self._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.")
                slots -= 1
                continue
            with cache_lock(job_dir, _EXECUTION_LOCK, 0) as idle:
                if not idle or not self._native_is_idle(job_dir):
                    continue
                if self.queue_mode == "celery":
                    # A producer may still be recording confirmation for the original delivery.
                    with cache_lock(job_dir, _DISPATCH_LOCK, 0) as dispatch_idle:
                        if not dispatch_idle:
                            continue
                        self._requeue_interrupted(job_id)
            if self.queue_mode == "local":
                self._submit_local(job_id)
            slots -= 1

    def _requeue_interrupted(self, job_id: str) -> None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status != "running" or record.cancel_requested:
                return
            attempts = record.request_data.get("renderAttempts", 1)
            deadline = record.request_data.get("renderBudgetDeadline")
            now = datetime.now(UTC)
            budget_expired = deadline is not None and datetime.fromisoformat(deadline) <= now
            exhausted = attempts >= _MAX_RENDER_ATTEMPTS or budget_expired
            values: dict[str, Any] = {
                "status": "failed" if exhausted else "queued",
                "message": _INTERRUPTION_LIMIT_MESSAGE if exhausted else "Render interrupted. Waiting to restart.",
                "updated_at": now,
            }
            if budget_expired:
                values["message"] = _CANDIDATE_BUDGET_MESSAGE
                values["request_data"] = {**record.request_data,
                                          "diagnostics": [_candidate_budget_issue().model_dump(mode="json", by_alias=True)]}
            elif not exhausted:
                values["request_data"] = {**record.request_data, "renderAttempts": attempts,
                                          "dispatchConfirmed": False, "dispatchAttempts": 0}
            session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id,
                RenderJobRecord.status == "running", RenderJobRecord.cancel_requested.is_(False)).values(**values))

    @staticmethod
    def _native_is_idle(job_dir: Path, timeout: float = 0) -> bool:
        with cache_lock(job_dir, _NATIVE_LOCK, timeout) as idle:
            return idle

    def recover_until_stopped(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.recover_queued(stop)
            except Exception:
                _logger.exception("Could not recover the render queue")
            stop.wait(1)

    def run_queued(self, job_id: str) -> RenderJob | None:
        self._execute(job_id, _ActiveJob())
        return self.get(job_id)

    def _execute(self, job_id: str, active: _ActiveJob) -> None:
        try:
            job_dir = self._job_dir(job_id)
            if self.remote is not None:
                with cache_lock(job_dir, _EXECUTION_LOCK, 0) as acquired:
                    if acquired:  # Another editor process may already follow this job.
                        self.remote.run(job_id, active)
                return
            with session_scope() as session:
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

    def _set_status(self, job_id: str, status: JobStatus, message: str | None = None, *,
                    diagnostics: list[ValidationIssue] | None = None, only_queued: bool = False,
                    manifest: ArtifactManifest | None = None, stage: ActiveRenderStage | None = None,
                    transaction: Session | None = None) -> RenderJob | None:
        with (session_scope() if transaction is None else nullcontext(transaction)) as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            deadline = record.request_data.get("renderBudgetDeadline")
            if status == "succeeded" and deadline and datetime.fromisoformat(deadline) <= datetime.now(UTC):
                status, message, manifest = "failed", _CANDIDATE_BUDGET_MESSAGE, None
                diagnostics = [_candidate_budget_issue()]
            values: dict[str, Any] = {"status": status, "message": message, "updated_at": datetime.now(UTC)}
            if diagnostics:
                values["request_data"] = {**record.request_data,
                    "diagnostics": [issue.model_dump(by_alias=True, mode="json") for issue in diagnostics]}
            if manifest is not None:
                values["artifact_path"] = manifest.artifact
                values["request_data"] = {**record.request_data, "manifest": manifest.model_dump(mode="json", by_alias=True)}
            if stage is not None:
                values["request_data"] = {**record.request_data, "renderStage": stage}
            states = ("running",) if stage is not None else ("queued",) if only_queued else ("queued", "running")
            session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id,
                RenderJobRecord.status.in_(states), RenderJobRecord.cancel_requested.is_(False)).values(**values)
                .execution_options(synchronize_session=False))
            session.refresh(record)
            return self._job_from_record(record)

    def _begin_attempt(self, job_id: str) -> RenderJob | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status not in {"queued", "running"} or record.cancel_requested:
                return None
            attempts = record.request_data.get("renderAttempts", 1 if record.status == "running" else 0)
            now = datetime.now(UTC)
            metadata = dict(record.request_data)
            budget = metadata.get("renderBudgetSeconds")
            deadline = metadata.get("renderBudgetDeadline")
            if budget is not None and deadline is None:
                deadline = (now + timedelta(seconds=budget)).isoformat()
                metadata["renderBudgetDeadline"] = deadline
            budget_expired = deadline is not None and datetime.fromisoformat(deadline) <= now
            exhausted = attempts >= _MAX_RENDER_ATTEMPTS
            message = "Preparing the saved scene for ManimCE."
            if exhausted:
                message = _INTERRUPTION_LIMIT_MESSAGE
            elif attempts:
                message = "Restarting the interrupted ManimCE render."
            if budget_expired:
                message = _CANDIDATE_BUDGET_MESSAGE
                metadata["diagnostics"] = [_candidate_budget_issue().model_dump(mode="json", by_alias=True)]
            failed = exhausted or budget_expired
            if (record.owner_id is not None and not failed and self.queue_mode == "worker"
                    and _another_account_is_waiting(session, record)):
                raise RenderAccountBusy  # The worker task retries in a few seconds; the waiting account goes first.
            if record.owner_id is not None and not failed:
                try:
                    reserve_render_slot(session, record.owner_id, job_id, self.timeout_seconds)
                except HTTPException as error:
                    failed, message = True, str(error.detail)
            changed = session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id,
                RenderJobRecord.status.in_(("queued", "running")), RenderJobRecord.cancel_requested.is_(False)).values(
                status="failed" if failed else "running", message=message, updated_at=now,
                request_data={**metadata, "renderStage": "preparing",
                              "renderAttempts": attempts if failed else attempts + 1})
                .execution_options(synchronize_session=False)).rowcount
            if not changed or failed:
                return None
            session.refresh(record)
            return self._job_from_record(record)

    def _run(self, job_id: str, quality: str, active: _ActiveJob) -> None:
        if active.cancelled.is_set() or self._cancel_requested(job_id):
            self._set_status(job_id, "cancelled", "Render cancelled before it started.")
            return
        job_dir = self._job_dir(job_id)
        log_path = job_dir / "render.log"
        job = self._begin_attempt(job_id)
        if job is None:
            return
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
        try:
            if sandbox_required():  # Local mode keeps every attempt's media for inspection.
                self._remove_earlier_attempts(job_dir, media_dir)
            media_dir.mkdir()
            command = get_engine().render_command(job_dir / "scene.py", media_dir, quality)
            env = self._renderer_environment()
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            with session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                metadata = dict(record.request_data or {}) if record else {}
            code = (job_dir / "scene.py").read_text(encoding="utf-8")
            identity = render_identity(code, ir_digest=metadata.get("irDigest"),
                                       compiler=metadata.get("compilerVersion"), profile=metadata.get("renderProfile"))
            command = self._frame_capture_command(command, job_dir, media_dir, identity.ir_digest, identity.render_profile)
            if sandbox_required():
                command = self._sandbox_command(job_dir / "scene.py", media_dir, quality,
                                                timeout=_candidate_budget_remaining(deadline, self.timeout_seconds))
            _candidate_budget_remaining(deadline, self.timeout_seconds)
            started_at = datetime.now(UTC)
            if active.cancelled.is_set() or self._cancel_requested(job_id):
                final_job = self._set_status(job_id, "cancelled", "Render cancelled during preparation.")
                return
            with log_path.open("a", encoding="utf-8", errors="replace") as log:
                log.write(f"\nStarting ManimCE renderer, attempt {job.attempt}.\n")
                log.write(f"Command: {' '.join(command)}\n\n")
                log.flush()
                final_job = self._set_status(job_id, "running", "ManimCE is rendering the scene.", stage="running")
                if final_job is None or final_job.status != "running":
                    return
                supervisor = Path(__file__).with_name("render_supervisor.py").resolve()
                native_started = time.monotonic()
                process = subprocess.Popen([sys.executable, str(supervisor), str(job_dir), _NATIVE_LOCK, *command],
                    cwd=job_dir, env=env, stdin=subprocess.PIPE, stdout=log,
                    stderr=subprocess.STDOUT, text=True, creationflags=creationflags,
                    start_new_session=os.name != "nt")
                with self.lock:
                    active.process = process
                encoding_marker = media_dir / "encoding.started"
                encoding_seen = False
                while True:
                    if not encoding_seen and encoding_marker.is_file():
                        self._set_status(job_id, "running", "ManimCE is finalizing the MP4.", stage="encoding")
                        encoding_seen = True
                    if process.poll() is not None:
                        break
                    if active.cancelled.is_set() or self._cancel_requested(job_id):
                        final_job = self._set_status(job_id, "cancelled", "Render cancelled.")
                        return
                    if time.monotonic() - started > self.timeout_seconds:
                        raise TimeoutError(f"Render exceeded the {self.timeout_seconds}-second limit.")
                    try:
                        process.wait(timeout=_candidate_budget_remaining(deadline, 0.25))
                    except subprocess.TimeoutExpired:
                        pass
                return_code = process.returncode
                native_duration_ms = elapsed_ms(native_started)
                _record_sandbox_memory(job_id, job.attempt, media_dir)
                if active.cancelled.is_set() or self._cancel_requested(job_id):
                    final_job = self._set_status(job_id, "cancelled", "Render cancelled.")
                    return
                if return_code == SANDBOX_BUSY:  # Not a scene problem: no sandbox slot became free in time.
                    raise RuntimeError("The render service stayed busy for two minutes. Render the scene again in a minute.")
                if return_code != 0:
                    diagnostics = _runtime_diagnostics(job_dir, log_path)
                    raise RuntimeError(f"ManimCE exited with code {return_code}.")
                final_job = self._set_status(job_id, "running", "Checking the MP4 and assessing frames.", stage="verifying")
                if final_job is None or final_job.status != "running":
                    return
                trace = job_dir / "native-labels.json"
                trace.unlink(missing_ok=True)
                attempt_trace = media_dir / trace.name
                if attempt_trace.is_file():
                    attempt_trace.replace(trace)
                candidates = sorted(media_dir.rglob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
                candidates = [path for path in candidates if path.is_file() and path.stat().st_size > 1024
                              and "partial_movie_files" not in path.parts]
                if not candidates:
                    raise RuntimeError("ManimCE finished without producing a verified MP4 artifact.")
                with candidates[0].open("rb") as artifact:
                    if artifact.read(8)[4:8] != b"ftyp":
                        raise RuntimeError("ManimCE output did not contain a valid MP4 file signature.")
                shutil.copy2(candidates[0], output_path)
                with stage("artifact_verification", job_id=job_id, attempt=job.attempt):
                    if deadline is None:
                        verification = verify_video(output_path, self.timeout_seconds)
                    else:
                        remaining = _candidate_budget_remaining(deadline, self.timeout_seconds)
                        verification = verify_video(output_path, self.timeout_seconds, deadline=time.monotonic() + remaining)
                    verify_profile(verification, identity.render_profile)
                with stage("visual_evaluation", job_id=job_id, attempt=job.attempt) as observation:
                    visual_report = self._assess_output(output_path, verification, identity.ir_digest, identity.render_profile,
                                                        timeout=_candidate_budget_remaining(deadline, 30))
                    observation.update(visual_status=visual_report.status, sampled_frames=len(visual_report.samples),
                                       finding_count=len(visual_report.findings) + visual_report.omitted_findings)
                environment_after = capture_environment(code)
                if active.cancelled.is_set() or self._cancel_requested(job_id):
                    final_job = self._set_status(job_id, "cancelled", "Render cancelled during verification.")
                    return
                _candidate_budget_remaining(deadline, self.timeout_seconds)
                manifest = ArtifactManifest(
                    jobId=job_id, projectId=metadata.get("irProjectId", metadata.get("projectId", job.project_id)),
                    sceneId=job.scene_id, revision=job.revision,
                    identity=identity, startedAt=started_at, completedAt=datetime.now(UTC),
                    artifact=str(output_path), verification=verification,
                    environmentStable=identity.environment == environment_after,
                    diagnostics=identity.environment.findings + environment_after.findings,
                    visualReport=visual_report,
                )
                final_job = self._publish_output(job_id, output_path, manifest)
                if final_job is None or final_job.status != "succeeded":
                    return
                log.write(f"\nVerified output.mp4 ({(job_dir / 'output.mp4').stat().st_size} bytes) in {time.monotonic() - started:.1f}s.\n")
                log.write(f"Visual assessment: {visual_report.status}, {len(visual_report.samples)} sampled frames.\n")
        except Exception as error:  # The job record reports the failure; the API worker remains available.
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
            final_job = self._set_status(job_id, status, message, diagnostics=diagnostics)
        finally:
            if active.process is not None:
                self._stop_supervised_render(active.process)
            active.process = None
            outcome = final_job.status if final_job is not None else "missing"
            if sandbox_required():
                shutil.rmtree(media_dir, ignore_errors=True)
                if outcome != "succeeded":
                    output_path.unlink(missing_ok=True)
                release_render_slot(job_id)
            record_telemetry("render_finished", job_id=job_id, attempt=job.attempt,
                             outcome="interrupted" if outcome == "running" else outcome,
                             duration_ms=elapsed_ms(started), native_duration_ms=native_duration_ms, error_type=error_type)

    @staticmethod
    def _remove_earlier_attempts(job_dir: Path, current: Path) -> None:
        """A worker killed mid-render never cleans its media-N directory, which can hold a full-size MP4
        outside any quota; the retry removes what earlier attempts left behind."""
        for earlier in job_dir.glob("media-*"):
            if earlier != current and re.fullmatch(r"media-\d+", earlier.name) and earlier.is_dir() and not earlier.is_symlink():
                shutil.rmtree(earlier, ignore_errors=True)

    def _sandbox_command(self, source: Path, media: Path, quality: str, *, timeout: float | None = None) -> list[str]:
        socket_path = os.environ.get("MANIM_STUDIO_SANDBOX_SOCKET", "")
        if sys.platform != "linux" or not socket_path or not Path(socket_path).is_absolute():
            raise RuntimeError("Hosted rendering requires a configured Linux render sandbox.")
        return [sys.executable, str(Path(__file__).with_name("sandbox_transport.py")), "client", socket_path,
                str(source), str(media), quality, str(max(1, min(600, math.floor(timeout or self.timeout_seconds))))]

    def _publish_output(self, job_id: str, output_path: Path, manifest: ArtifactManifest) -> RenderJob | None:
        persisted: list[str] = []
        try:
            with session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return None
                if record.owner_id is not None:
                    ensure_storage_space(session, record.owner_id, manifest.verification.size_bytes)
                session.refresh(record, with_for_update=True)
                if record.cancel_requested or record.status != "running":
                    return self._job_from_record(record)
                deadline = record.request_data.get("renderBudgetDeadline")
                if deadline and datetime.fromisoformat(deadline) <= datetime.now(UTC):
                    raise CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
                artifact = self.artifact_store.persist_file(output_path, f"renders/{job_id}/output.mp4")
                persisted.append(artifact)
                published = manifest.model_copy(update={"artifact": artifact})
                manifest_path = output_path.with_name("manifest.json")
                atomic_json(manifest_path, published.model_dump_json(by_alias=True, indent=2).encode())
                persisted.append(self.artifact_store.persist_file(manifest_path, f"renders/{job_id}/manifest.json", "application/json"))
                completed = self._set_status(job_id, "succeeded", "Render completed and the MP4 artifact was verified.",
                                             manifest=published, transaction=session)
                if completed is None or completed.status != "succeeded":
                    raise CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
                return completed
        except Exception:
            for location in persisted:
                try:
                    self.artifact_store.delete(location)
                except Exception:
                    _logger.warning("Could not clean up an unpublished render artifact for %s", job_id)
            raise

    @staticmethod
    def _stop_supervised_render(process: subprocess.Popen[str]) -> None:
        if process.stdin is not None:
            process.stdin.close()
        if process.poll() is None:
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def _frame_capture_command(self, command: list[str], job_dir: Path, media_dir: Path, ir_digest: str | None,
                               profile: dict[str, Any]) -> list[str]:
        source = job_dir / "scene.ir.json"
        if command[1:3] != ["-m", "manim"]:
            return command
        launcher = Path(__file__).with_name("native_label_capture.py").resolve()
        launcher_command = [command[0], str(launcher), str(media_dir / "encoding.started")]
        without_capture = [*launcher_command, "", *command[3:]]
        if not ir_digest or not source.is_file():
            return without_capture
        try:
            from .visual.assessment import sample_plan
            from .visual.labels import annotation_nodes
            from .visual.layout import MAX_LAYOUT_OBJECTS, layout_nodes

            ir = AnimationSceneIR.model_validate_json(source.read_bytes())
            if ir.digest() != ir_digest or ir.backend.scene_class != "Scene":
                return without_capture
            labels = annotation_nodes(ir)
            layout = layout_nodes(ir)
            if not labels and not layout:
                return without_capture
            duration = max((event.end or event.start + event.duration for event in ir.events), default=.2)
            fps = int(profile.get("frameRate", ir.config.frame_rate))
            targets: dict[int, dict[str, Any]] = {}
            for request in sample_plan(ir.events, duration, fps):
                if "scene_end" in request.reasons and request.time > 0:
                    continue
                index = math.ceil(request.time * fps - .0001)
                target = targets.setdefault(index, {"index": index, "requestedTime": request.time, "reasons": []})
                target["reasons"] = sorted(set(target["reasons"]) | set(request.reasons))
            plan = media_dir / "label-plan.json"
            atomic_json(plan, json.dumps({"irDigest": ir_digest, "duration": duration,
                "variables": {node_id: _var(node_id) for node_id in labels[:32]}, "truncated": len(labels) > 32,
                "layoutVariables": {node_id: _var(node_id) for node_id in layout[:MAX_LAYOUT_OBJECTS]},
                "layoutTruncated": len(layout) > MAX_LAYOUT_OBJECTS,
                "targets": list(targets.values())}).encode())
            return [*launcher_command, str(plan.resolve()), *command[3:-2], "--disable_caching", *command[-2:]]
        except (ImportError, OSError, ValueError):
            return without_capture

    def _assess_output(self, video: Path, verification: VideoVerification, ir_digest: str | None,
                       profile: dict[str, Any], *, timeout: float) -> VisualReport:
        source = video.with_name("scene.ir.json")
        if not source.is_file() or not ir_digest:
            return VisualReport.not_run("This job has no compiled scene snapshot for visual assessment.", ir_digest)
        payload = json.dumps({"irDigest": ir_digest, "verification": verification.model_dump(by_alias=True),
                              "background": profile.get("background", "#101722")}).encode()
        try:
            result = subprocess.run(
                [sys.executable, "-m", "app.visual.assessment", str(video.resolve()), str(source.resolve())],
                cwd=Path(__file__).resolve().parents[1], env=self._renderer_environment(),
                input=payload, capture_output=True, check=True, timeout=min(timeout, self.timeout_seconds),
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
    def _terminate_process(process: subprocess.Popen[str]) -> None:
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

    @staticmethod
    def _renderer_environment() -> dict[str, str]:
        return renderer_environment()

    def manifest(self, job_id: str) -> ArtifactManifest | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status != "succeeded":
                return None
            payload = (record.request_data or {}).get("manifest")
            return ArtifactManifest.model_validate(payload) if payload else None

    def get(self, job_id: str) -> RenderJob | None:
        return self._read_job(job_id)

    def for_project(self, project_id: str) -> list[RenderJob]:
        with session_scope() as session:
            records = session.scalars(
                select(RenderJobRecord)
                .where(RenderJobRecord.project_id == project_id)
                .order_by(RenderJobRecord.created_at.desc())
            ).all()
            return [self._job_from_record(record) for record in records]

    def logs(self, job_id: str) -> str | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            location = record.logs_path
        path = self.artifact_store.local_path(location)
        if path is not None:
            return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        try:
            return self.artifact_store.read_text(location)
        except Exception:
            return None

    def artifact_location(self, job_id: str) -> str | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status != "succeeded":
                return None
            location = record.artifact_path or str(self._job_dir(job_id) / "output.mp4")
        path = self.artifact_store.local_path(location)
        if path is not None:
            return location if path.is_file() else None
        return location

    def queued_ahead(self, job_id: str) -> int | None:
        """How many renders, from any account, are queued or running ahead of this queued one (a count only).

        The caller must already have checked that the job belongs to the person asking.
        """
        token = account_id.set(None)  # Count every account's work; only the number leaves this method.
        try:
            with session_scope() as session:
                created = session.scalar(select(RenderJobRecord.created_at).where(
                    RenderJobRecord.id == job_id, RenderJobRecord.status == "queued"))
                if created is None:
                    return None
                return session.scalar(select(func.count()).select_from(RenderJobRecord).where(
                    RenderJobRecord.status.in_(("queued", "running")), RenderJobRecord.created_at < created)) or 0
        finally:
            account_id.reset(token)

    def cancel(self, job_id: str) -> RenderJob | None:
        task_id: str | None = None
        with self.lock:
            active = self.active.get(job_id)
            with session_scope() as session:
                changed = session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id,
                    RenderJobRecord.status.in_(("queued", "running"))).values(cancel_requested=True, status="cancelled",
                    message="Cancellation requested.", updated_at=datetime.now(UTC))).rowcount
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return None
                if changed:
                    task_id = record.task_id
                    if self.queue_mode == "remote" and (record.request_data or {}).get("remoteJobId"):
                        # The runner (or recovery after a restart) tells the renderer to stop.
                        record.request_data = {**record.request_data, "remoteCancelPending": True}
                    if active is not None:
                        active.cancelled.set()
                        if active.future and active.future.cancel():
                            record.message = "Render cancelled before it started."
                            self.active.pop(job_id, None)
                response = self._job_from_record(record)
        if task_id and self.queue_mode == "celery":
            try:
                from .celery_app import celery_app
                celery_app.control.revoke(task_id, terminate=False)
            except Exception:
                # The worker also polls the durable cancel_requested flag.
                pass
        return response

    def delete(self, job_id: str) -> bool:
        """Delete a finished render and everything it stored; False when the caller cannot see it.

        The record goes first, so the account's quota is released even if removing a stored file fails;
        a leftover file is logged and no longer counted.
        """
        with self.lock:
            with session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return False
                if record.status in {"queued", "running"} or job_id in self.active:
                    raise RenderStillActive("Cancel this render and wait for it to stop before deleting it.")
                locations = [location for location in (record.artifact_path, record.logs_path) if location]
                if record.artifact_path and record.artifact_path.endswith("/output.mp4"):
                    locations.append(f"{record.artifact_path.removesuffix('/output.mp4')}/manifest.json")
                session.delete(record)
        for location in dict.fromkeys(locations):
            if self.artifact_store.local_path(location) is not None:
                continue  # Local files live in the job directory removed below.
            try:
                self.artifact_store.delete(location)
            except Exception:
                _logger.warning("Could not delete a stored file of deleted render %s", job_id)
        job_dir = self._job_dir(job_id)
        if job_dir.is_dir() and not job_dir.is_symlink() and job_dir.resolve().parent == self.root.resolve():
            shutil.rmtree(job_dir, ignore_errors=True)
        return True


def _another_account_is_waiting(session: Session, record: RenderJobRecord) -> bool:
    """Take turns: yield when another account has a render waiting and this account was served since it was queued.

    Without this, one account's queue (up to MANIM_STUDIO_ACCOUNT_QUEUED_RENDERS) runs back to back while
    everyone else waits behind it. Runs in the worker, which sees every account.
    """
    oldest_waiting = session.scalar(select(func.min(RenderJobRecord.created_at)).where(
        RenderJobRecord.status == "queued", RenderJobRecord.owner_id.is_not(None),
        RenderJobRecord.owner_id != record.owner_id))
    if oldest_waiting is None:
        return False
    return session.scalar(select(func.count()).select_from(RenderJobRecord).where(
        RenderJobRecord.owner_id == record.owner_id, RenderJobRecord.id != record.id,
        RenderJobRecord.status != "queued", RenderJobRecord.updated_at >= oldest_waiting)) > 0


def job_response(job: RenderJob) -> RenderJobResponse:
    artifact = f"/api/renders/{job.id}/artifacts" if job.status == "succeeded" else None
    return RenderJobResponse(id=job.id, status=job.status, stage=job.stage, attempt=job.attempt, createdAt=job.created_at,
        updatedAt=job.updated_at, projectId=job.project_id, sceneId=job.scene_id,
        revision=job.revision, sceneName=job.scene_name, message=job.message, artifactUrl=artifact,
        logsUrl=f"/api/renders/{job.id}/logs", diagnostics=job.diagnostics,
        manifestUrl=f"/api/renders/{job.id}/manifest" if job.status == "succeeded" and job.has_manifest else None,
        visualStatus=job.visual_status if job.status == "succeeded" else None,
        visualFindingCount=job.visual_finding_count if job.status == "succeeded" else 0,
        budgetSeconds=job.budget_seconds, budgetDeadline=job.budget_deadline)
