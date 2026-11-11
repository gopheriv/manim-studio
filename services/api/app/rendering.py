from __future__ import annotations

import json
import hashlib
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from .artifact_storage import ArtifactStore, create_artifact_store
from .db import session_scope
from .engine import get_engine
from .models import RenderJobRecord
from .schemas import NodeGraph, RenderJobResponse, SceneConfig, TimelineEvent
from .storage import data_root

JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class RenderJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    message: str | None = None
    project_id: str | None = None
    scene_id: str | None = None
    revision: str | None = None
    scene_name: str | None = None


class _ActiveJob:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.cancelled = threading.Event()
        self.future: Future[None] | None = None


class RenderQueueUnavailable(RuntimeError):
    pass


class RenderManager:
    """Local render queue; it executes compiler-generated source in a bounded child process."""

    def __init__(self, max_workers: int | None = None, timeout_seconds: int | None = None,
                 queue_mode: str | None = None, artifact_store: ArtifactStore | None = None) -> None:
        max_workers = max_workers or int(os.environ.get("MANIM_STUDIO_RENDER_WORKERS", "1"))
        timeout_seconds = timeout_seconds or int(os.environ.get("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS", "240"))
        self.queue_mode = (queue_mode or os.environ.get("MANIM_STUDIO_RENDER_QUEUE", "local")).lower()
        if self.queue_mode not in {"local", "celery", "worker"}:
            raise ValueError("MANIM_STUDIO_RENDER_QUEUE must be 'local' or 'celery'.")
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="manim-render") if self.queue_mode == "local" else None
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

    def preview_frame(self, code: str, time_seconds: float) -> tuple[bytes, int]:
        """Render one cached low-quality scene and extract a still frame at the requested time."""
        started = time.monotonic()
        preview_root = data_root() / "previews"
        preview_root.mkdir(parents=True, exist_ok=True)
        cache_key = hashlib.sha256(code.encode("utf-8")).hexdigest()
        cached_video = preview_root / f"{cache_key}.mp4"
        with self.preview_lock:
            if not cached_video.is_file():
                self._render_preview_video(code, cached_video, preview_root)
                self._prune_preview_cache(preview_root, cached_video)
            image = self._extract_preview_frame(cached_video, max(0.0, time_seconds))
        return image, round((time.monotonic() - started) * 1000)

    def _render_preview_video(self, code: str, cached_video: Path, preview_root: Path) -> None:
        with tempfile.TemporaryDirectory(prefix="render-", dir=preview_root) as temp_name:
            job_dir = Path(temp_name)
            source = job_dir / "scene.py"
            source.write_text(code, encoding="utf-8")
            media_dir = job_dir / "media"
            command = get_engine().render_command(source, media_dir, "preview")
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
                if process.returncode != 0:
                    detail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
                    raise RuntimeError(f"ManimCE exited with code {process.returncode}. {detail}")
            candidates = sorted(media_dir.rglob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
            candidates = [path for path in candidates if path.is_file() and path.stat().st_size > 1024]
            if not candidates:
                raise RuntimeError("ManimCE finished without producing a preview MP4.")
            with candidates[0].open("rb") as artifact:
                if artifact.read(8)[4:8] != b"ftyp":
                    raise RuntimeError("ManimCE preview did not contain a valid MP4 file signature.")
            temporary_video = cached_video.with_suffix(".tmp.mp4")
            shutil.copy2(candidates[0], temporary_video)
            os.replace(temporary_video, cached_video)

    @staticmethod
    def _prune_preview_cache(preview_root: Path, keep: Path, max_entries: int = 8) -> None:
        cached = sorted(preview_root.glob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
        retained = 0
        for path in cached:
            if path == keep:
                retained += 1
                continue
            if retained < max_entries:
                retained += 1
                continue
            path.unlink(missing_ok=True)

    def _extract_preview_frame(self, video: Path, time_seconds: float) -> bytes:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise FileNotFoundError("FFmpeg is required to extract a preview frame.")
        prefix = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        output = ["-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"]
        environment = self._renderer_environment()

        def extract(arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(prefix + arguments + output, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=environment, timeout=self.timeout_seconds, check=False)

        try:
            result = extract(["-i", str(video), "-ss", f"{time_seconds:.6f}"])
            if result.returncode == 0 and not result.stdout:
                # The timeline can end after the final frame's timestamp. Decode only the tail.
                result = extract(["-sseof", "-0.25", "-i", str(video), "-vf", "reverse"])
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(f"Preview frame extraction exceeded the {self.timeout_seconds}-second limit.") from error
        if result.returncode != 0 or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            detail = result.stderr.decode("utf-8", errors="replace")[-1200:]
            raise RuntimeError(f"FFmpeg could not extract a frame at {time_seconds:.3f}s. {detail}")
        return result.stdout

    @staticmethod
    def _job_from_record(record: RenderJobRecord) -> RenderJob:
        metadata = record.request_data or {}
        return RenderJob(
            id=record.id,
            status=record.status,
            created_at=record.created_at,
            updated_at=record.updated_at,
            message=record.message,
            project_id=record.project_id,
            scene_id=metadata.get("sceneId"),
            revision=metadata.get("revision"),
            scene_name=metadata.get("sceneName"),
        )

    def _write_job(self, job: RenderJob) -> None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job.id)
            if record is None:
                record = RenderJobRecord(
                    id=job.id,
                    project_id=job.project_id,
                    status=job.status,
                    quality="preview",
                    created_at=job.created_at,
                    updated_at=job.updated_at,
                    message=job.message,
                    request_data={},
                    cancel_requested=False,
                    logs_path=str(self._job_dir(job.id) / "render.log"),
                )
                session.add(record)
            else:
                record.status = job.status
                record.updated_at = job.updated_at
                record.message = job.message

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
               revision: str | None = None, scene_name: str | None = None) -> RenderJob:
        now = datetime.now(timezone.utc)
        job = RenderJob(id=str(uuid4()), status="queued", created_at=now, updated_at=now,
                        project_id=project_id, scene_id=scene_id, revision=revision, scene_name=scene_name)
        job_dir = self._job_dir(job.id)
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "scene.py").write_text(code, encoding="utf-8")
        (job_dir / "request.json").write_text(json.dumps({
            "graph": graph.model_dump(by_alias=True),
            "timeline": [event.model_dump(by_alias=True) for event in timeline],
            "scene": scene.model_dump(by_alias=True),
            "sceneId": scene_id,
            "revision": revision,
            "sceneName": scene_name,
        }, indent=2), encoding="utf-8")
        (job_dir / "render.log").write_text("Queued for rendering.\n", encoding="utf-8")
        self._write_job(job)
        with session_scope() as session:
            record = session.get(RenderJobRecord, job.id)
            if record is not None:
                record.quality = scene.quality
                record.request_data = {
                    "graph": graph.model_dump(by_alias=True),
                    "timeline": [event.model_dump(by_alias=True) for event in timeline],
                    "scene": scene.model_dump(by_alias=True),
                    "sceneId": scene_id,
                    "revision": revision,
                    "sceneName": scene_name,
                }
        active = _ActiveJob()
        if self.queue_mode == "local":
            with self.lock:
                self.active[job.id] = active
                assert self.executor is not None
                active.future = self.executor.submit(self._run, job.id, scene.quality, active)
        if self.queue_mode == "celery":
            try:
                from .celery_app import celery_app
                result = celery_app.send_task("manim_studio.render_job", args=[job.id], task_id=job.id)
                with session_scope() as session:
                    record = session.get(RenderJobRecord, job.id)
                    if record is not None:
                        record.task_id = result.id
            except Exception as error:
                with self.lock:
                    self.active.pop(job.id, None)
                self._set_status(job.id, "failed", f"Could not queue render job: {error}")
                raise RenderQueueUnavailable("The render queue is unavailable. Check the Redis connection and try again.") from error
        elif self.queue_mode == "worker":
            raise RuntimeError("RenderManager in worker mode cannot enqueue new jobs.")
        return job

    def run_queued(self, job_id: str) -> RenderJob | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            if record.status in {"succeeded", "failed", "cancelled"} or record.cancel_requested:
                return self._job_from_record(record)
            quality = record.quality
        active = _ActiveJob()
        with self.lock:
            self.active[job_id] = active
        self._run(job_id, quality, active)
        return self.get(job_id)

    def _set_status(self, job_id: str, status: JobStatus, message: str | None = None) -> RenderJob | None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            if record.cancel_requested and status in {"queued", "running", "succeeded"}:
                record.status = "cancelled"
                record.message = "Render cancelled."
            else:
                record.status = status
                record.message = message
            record.updated_at = datetime.now(timezone.utc)
            return self._job_from_record(record)

    def _run(self, job_id: str, quality: str, active: _ActiveJob) -> None:
        if active.cancelled.is_set() or self._cancel_requested(job_id):
            self._set_status(job_id, "cancelled", "Render cancelled before it started.")
            return
        job_dir = self._job_dir(job_id)
        log_path = job_dir / "render.log"
        job = self._set_status(job_id, "running", "ManimCE is rendering the scene.")
        if job is None or job.status == "cancelled":
            return
        media_dir = job_dir / "media"
        command = get_engine().render_command(job_dir / "scene.py", media_dir, quality)
        env = self._renderer_environment()
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        started = time.monotonic()
        try:
            with log_path.open("a", encoding="utf-8", errors="replace") as log:
                log.write("\nStarting ManimCE renderer.\n")
                log.write(f"Command: {' '.join(command)}\n\n")
                log.flush()
                process = subprocess.Popen(command, cwd=job_dir, env=env, stdout=log,
                    stderr=subprocess.STDOUT, text=True, creationflags=creationflags,
                    start_new_session=os.name != "nt")
                with self.lock:
                    active.process = process
                while process.poll() is None:
                    if active.cancelled.is_set() or self._cancel_requested(job_id):
                        self._terminate_process(process)
                        self._set_status(job_id, "cancelled", "Render cancelled.")
                        return
                    if time.monotonic() - started > self.timeout_seconds:
                        self._terminate_process(process)
                        raise TimeoutError(f"Render exceeded the {self.timeout_seconds}-second limit.")
                    try:
                        process.wait(timeout=0.25)
                    except subprocess.TimeoutExpired:
                        pass
                return_code = process.returncode
                if active.cancelled.is_set() or self._cancel_requested(job_id):
                    self._set_status(job_id, "cancelled", "Render cancelled.")
                    return
                if return_code != 0:
                    raise RuntimeError(f"ManimCE exited with code {return_code}.")
                candidates = sorted(media_dir.rglob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
                candidates = [path for path in candidates if path.is_file() and path.stat().st_size > 1024]
                if not candidates:
                    raise RuntimeError("ManimCE finished without producing a verified MP4 artifact.")
                with candidates[0].open("rb") as artifact:
                    if artifact.read(8)[4:8] != b"ftyp":
                        raise RuntimeError("ManimCE output did not contain a valid MP4 file signature.")
                output_path = job_dir / "output.mp4"
                shutil.copy2(candidates[0], output_path)
                artifact_location = self.artifact_store.persist_file(
                    output_path, f"renders/{job_id}/output.mp4"
                )
                with session_scope() as session:
                    record = session.get(RenderJobRecord, job_id)
                    if record is not None:
                        record.artifact_path = artifact_location
                log.write(f"\nVerified output.mp4 ({(job_dir / 'output.mp4').stat().st_size} bytes) in {time.monotonic() - started:.1f}s.\n")
            self._set_status(job_id, "succeeded", "Render completed and the MP4 artifact was verified.")
        except Exception as error:  # The job record reports the failure; the API worker remains available.
            with log_path.open("a", encoding="utf-8", errors="replace") as log:
                log.write(f"\nRender failed: {type(error).__name__}: {error}\n")
            status: JobStatus = "cancelled" if active.cancelled.is_set() else "failed"
            self._set_status(job_id, status, str(error))
        finally:
            with self.lock:
                active.process = None
                self.active.pop(job_id, None)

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
        allowed = {
            "PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
            "PYTHONUSERBASE", "TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
            "MPLCONFIGDIR", "LANG", "LC_ALL", "LC_CTYPE",
        }
        environment = {name: value for name, value in os.environ.items() if name in allowed}
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        return environment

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
            if record is None:
                return None
            location = record.artifact_path or str(self._job_dir(job_id) / "output.mp4")
        path = self.artifact_store.local_path(location)
        if path is not None:
            return location if path.is_file() else None
        return location

    def cancel(self, job_id: str) -> RenderJob | None:
        task_id: str | None = None
        with self.lock:
            active = self.active.get(job_id)
            if active is not None:
                active.cancelled.set()
            with session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return None
                if record.status in {"succeeded", "failed", "cancelled"}:
                    response = self._job_from_record(record)
                else:
                    was_queued = record.status == "queued"
                    record.cancel_requested = True
                    record.status = "cancelled"
                    if was_queued and active and active.future and active.future.cancel():
                        record.message = "Render cancelled before it started."
                        self.active.pop(job_id, None)
                    else:
                        record.message = "Cancellation requested."
                    record.updated_at = datetime.now(timezone.utc)
                    task_id = record.task_id
                    response = self._job_from_record(record)
        if task_id and self.queue_mode == "celery":
            try:
                from .celery_app import celery_app
                celery_app.control.revoke(task_id, terminate=False)
            except Exception:
                # The worker also polls the durable cancel_requested flag.
                pass
        return response


def job_response(job: RenderJob) -> RenderJobResponse:
    artifact = f"/api/renders/{job.id}/artifacts" if job.status == "succeeded" else None
    return RenderJobResponse(id=job.id, status=job.status, createdAt=job.created_at,
        updatedAt=job.updated_at, projectId=job.project_id, sceneId=job.scene_id,
        revision=job.revision, sceneName=job.scene_name, message=job.message, artifactUrl=artifact,
        logsUrl=f"/api/renders/{job.id}/logs")
