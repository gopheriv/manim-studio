"""Render job local/Celery/remote dispatch and crash-safe queue recovery."""
from __future__ import annotations

import logging
import threading
from contextvars import copy_context
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update

from ..models import RenderJobRecord
from ..render_cache import cache_lock
from ..telemetry import stage
from .models import (
    _CANDIDATE_BUDGET_MESSAGE,
    _DISPATCH_LOCK,
    _EXECUTION_LOCK,
    _INTERRUPTION_LIMIT_MESSAGE,
    _MAX_DISPATCH_ATTEMPTS,
    _MAX_RENDER_ATTEMPTS,
    _NATIVE_LOCK,
    RenderQueueUnavailable,
    _ActiveJob,
    _candidate_budget_issue,
)

if TYPE_CHECKING:
    from .manager import RenderManager

_logger = logging.getLogger(__name__)


class RenderDispatcher:
    def __init__(self, manager: RenderManager) -> None:
        self.manager = manager

    def submit_local(self, job_id: str) -> None:
        with self.manager.lock:
            if job_id in self.manager.active:
                return
            active = self.manager.active[job_id] = _ActiveJob()
            if self.manager.executor is None:
                self.manager.active.pop(job_id, None)
                raise RuntimeError("Local render executor is not initialized.")
            try:
                runner = partial(copy_context().run, self.manager._execute)
                active.future = self.manager.executor.submit(runner, job_id, active)
            except RuntimeError:
                self.manager.active.pop(job_id, None)
                _logger.warning("Local render %s remains queued for recovery", job_id)

    def dispatch_celery(self, job_id: str) -> None:
        from kombu.exceptions import OperationalError

        from .. import rendering as rendering_pkg
        from ..celery_app import celery_app

        job_dir = self.manager._job_dir(job_id)
        with cache_lock(job_dir, _DISPATCH_LOCK, 0) as acquired:
            if not acquired:
                return
            with rendering_pkg.session_scope() as session:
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
                with rendering_pkg.session_scope() as session:
                    session.execute(
                        update(RenderJobRecord)
                        .where(
                            RenderJobRecord.id == job_id,
                            RenderJobRecord.status == "queued",
                            RenderJobRecord.cancel_requested.is_(False),
                        )
                        .values(
                            request_data={**metadata, "dispatchAttempts": attempts},
                            updated_at=datetime.now(UTC),
                            status="failed" if exhausted else "queued",
                            message=(
                                "The render queue could not be reached after several attempts."
                                if exhausted
                                else "Waiting to reconnect to the render queue."
                            ),
                        )
                    )
                return
            except Exception as error:
                self.manager._set_status(job_id, "failed", "The render queue rejected the job.", only_queued=True)
                raise RenderQueueUnavailable(
                    "The render queue rejected the job. Check the worker configuration and try again."
                ) from error
            with rendering_pkg.session_scope() as session:
                session.execute(
                    update(RenderJobRecord)
                    .where(
                        RenderJobRecord.id == job_id,
                        RenderJobRecord.status == "queued",
                        RenderJobRecord.cancel_requested.is_(False),
                    )
                    .values(task_id=job_id, request_data={**metadata, "dispatchConfirmed": True})
                )

    def recover_queued(self, stop: threading.Event | None = None) -> None:
        """Resume dispatch and restart abandoned executions."""
        from .. import rendering as rendering_pkg

        if self.manager.queue_mode == "worker":
            return
        with self.manager.lock:
            active = tuple(self.manager.active)
        if self.manager.queue_mode == "remote":
            self.manager._recover_remote(active, stop)
            return
        limit = self.manager.max_workers - len(active) if self.manager.queue_mode == "local" else 16
        if limit <= 0:
            return
        unconfirmed = (
            RenderJobRecord.task_id.is_(None)
            if self.manager.queue_mode == "local"
            else RenderJobRecord.request_data["dispatchConfirmed"].as_boolean().is_not(True)
        )
        with rendering_pkg.session_scope() as session:
            jobs = session.scalars(
                select(RenderJobRecord.id)
                .where(
                    RenderJobRecord.status == "queued",
                    RenderJobRecord.cancel_requested.is_(False),
                    unconfirmed,
                    RenderJobRecord.id.not_in(active),
                )
                .order_by(RenderJobRecord.updated_at, RenderJobRecord.id)
                .limit(limit)
            ).all()
        for job_id in jobs:
            if stop is not None and stop.is_set():
                return
            if self.manager.queue_mode == "local":
                self.manager._submit_local(job_id)
            elif not (self.manager._job_dir(job_id) / "scene.py").is_file():
                self.manager._set_status(
                    job_id, "failed", "The saved render source is unavailable. Render the scene again.", only_queued=True
                )
            else:
                try:
                    self.manager._dispatch_celery(job_id)
                except RenderQueueUnavailable:
                    _logger.warning("Render queue rejected recovered job %s", job_id)
        remaining = limit - len(jobs) if self.manager.queue_mode == "local" else limit
        if remaining > 0:
            self.manager._recover_running(active, remaining, stop)

    def _recover_remote(self, active: tuple[str, ...], stop: threading.Event | None) -> None:
        """Follow queued and running remote jobs again after a restart, and finish forwarding cancellations."""
        from .. import rendering as rendering_pkg

        slots = self.manager.max_workers - len(active)
        if slots <= 0:
            return
        pending_cancel = RenderJobRecord.request_data["remoteCancelPending"].as_boolean().is_(True)
        with rendering_pkg.session_scope() as session:
            jobs = session.scalars(
                select(RenderJobRecord.id)
                .where(
                    RenderJobRecord.id.not_in(active),
                    (
                        (RenderJobRecord.status.in_(("queued", "running")) & RenderJobRecord.cancel_requested.is_(False))
                        | ((RenderJobRecord.status == "cancelled") & pending_cancel)
                    ),
                )
                .order_by(RenderJobRecord.updated_at, RenderJobRecord.id)
                .limit(slots)
            ).all()
        now = datetime.now(UTC).isoformat()
        for job_id in jobs:
            if stop is not None and stop.is_set():
                return
            job = self.manager._read_job(job_id)
            if job is None:
                continue
            if job.status == "cancelled":
                with rendering_pkg.session_scope() as session:
                    record = session.get(RenderJobRecord, job_id)
                    retry_at = (record.request_data or {}).get("remoteCancelRetryAt") if record else None
                if retry_at and retry_at > now:
                    continue
            if not self.manager._job_dir(job_id).is_dir():
                self.manager._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.")
                continue
            self.manager._submit_local(job_id)

    def _recover_running(self, active: tuple[str, ...], slots: int, stop: threading.Event | None) -> None:
        from .. import rendering as rendering_pkg

        filters = [
            RenderJobRecord.status == "running",
            RenderJobRecord.cancel_requested.is_(False),
            RenderJobRecord.id.not_in(active),
        ]
        if self.manager.queue_mode == "local":
            filters.append(RenderJobRecord.task_id.is_(None))
        with rendering_pkg.session_scope() as session:
            interrupted = session.scalars(
                select(RenderJobRecord.id).where(*filters).order_by(RenderJobRecord.updated_at, RenderJobRecord.id)
            ).all()
        for job_id in interrupted:
            if slots == 0 or (stop is not None and stop.is_set()):
                return
            job_dir = self.manager._job_dir(job_id)
            if not job_dir.is_dir():
                self.manager._set_status(job_id, "failed", "The saved render source is unavailable. Render the scene again.")
                slots -= 1
                continue
            with cache_lock(job_dir, _EXECUTION_LOCK, 0) as idle:
                if not idle or not self.manager._native_is_idle(job_dir):
                    continue
                if self.manager.queue_mode == "celery":
                    with cache_lock(job_dir, _DISPATCH_LOCK, 0) as dispatch_idle:
                        if not dispatch_idle:
                            continue
                        self.manager._requeue_interrupted(job_id)
            if self.manager.queue_mode == "local":
                self.manager._submit_local(job_id)
            slots -= 1

    def _requeue_interrupted(self, job_id: str) -> None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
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
                values["request_data"] = {
                    **record.request_data,
                    "diagnostics": [_candidate_budget_issue().model_dump(mode="json", by_alias=True)],
                }
            elif not exhausted:
                values["request_data"] = {
                    **record.request_data,
                    "renderAttempts": attempts,
                    "dispatchConfirmed": False,
                    "dispatchAttempts": 0,
                }
            session.execute(
                update(RenderJobRecord)
                .where(
                    RenderJobRecord.id == job_id,
                    RenderJobRecord.status == "running",
                    RenderJobRecord.cancel_requested.is_(False),
                )
                .values(**values)
            )

    @staticmethod
    def native_is_idle(job_dir: Path, timeout: float = 0) -> bool:
        with cache_lock(job_dir, _NATIVE_LOCK, timeout) as idle:
            return idle

    def recover_until_stopped(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.manager.recover_queued(stop)
            except Exception:
                _logger.exception("Could not recover the render queue")
            stop.wait(1)
