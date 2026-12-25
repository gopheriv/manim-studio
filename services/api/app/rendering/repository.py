"""Render job database persistence, idempotency replay, fairness, publishing, cancel, and deletion."""
from __future__ import annotations

import logging
import shutil
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..account_context import account_id
from ..account_quotas import RenderAccountBusy, ensure_storage_space, reserve_render_slot
from ..audio_policy import AUDIO_RENDER_UNAVAILABLE, recorded_audio_blocked
from ..models import RenderJobRecord, RenderSlotRecord, RenderSubmissionRecord
from ..render_identity import ArtifactManifest
from ..schemas import ActiveRenderStage, ValidationIssue
from .history import PAGE_SIZE, Boundary, list_history
from .models import (
    _CANDIDATE_BUDGET_MESSAGE,
    _INTERRUPTION_LIMIT_MESSAGE,
    _MAX_RENDER_ATTEMPTS,
    CandidateRenderBudgetExceeded,
    JobStatus,
    RenderJob,
    RenderStillActive,
    RenderSubmission,
    RenderSubmissionConflict,
    _candidate_budget_issue,
)

if TYPE_CHECKING:
    from .manager import RenderManager

_logger = logging.getLogger(__name__)


def _another_account_is_waiting(session: Session, record: RenderJobRecord) -> bool:
    """Take turns: yield when another account has a render waiting and this account was served since it was queued."""
    oldest_waiting = session.scalar(
        select(func.min(RenderJobRecord.created_at)).where(
            RenderJobRecord.status == "queued",
            RenderJobRecord.owner_id.is_not(None),
            RenderJobRecord.owner_id != record.owner_id,
        )
    )
    if oldest_waiting is None:
        return False
    return (
        session.scalar(
            select(func.count())
            .select_from(RenderJobRecord)
            .where(
                RenderJobRecord.owner_id == record.owner_id,
                RenderJobRecord.id != record.id,
                RenderJobRecord.status != "queued",
                RenderJobRecord.updated_at >= oldest_waiting,
            )
        )
        > 0
    )


class RenderRepository:
    def __init__(self, manager: RenderManager) -> None:
        self.manager = manager

    @staticmethod
    def job_from_record(record: RenderJobRecord) -> RenderJob:
        metadata = record.request_data or {}
        visual = (metadata.get("manifest") or {}).get("visualReport") or {}
        stage = (
            metadata.get("renderStage", "running")
            if record.status == "running"
            else ("completed" if record.status == "succeeded" else record.status)
        )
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
            has_audio=bool(metadata.get("hasAudio")),
            has_subtitles=bool(metadata.get("hasSubtitles")),
            progress=metadata.get("progress"),
            reused=metadata.get("reused"),
            renderer_backend=metadata.get("rendererBackend") or "cairo",
            formulas=metadata.get("formulas"),
            render_range=metadata.get("renderRange"),
            limit_seconds=metadata.get("renderLimitSeconds"),
            renderer_name=metadata.get("renderer") if metadata.get("remoteJobId") else None,
        )

    def replay_submission(self, submission: RenderSubmission) -> RenderJob | None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            return self.manager._replay(session, submission)

    def replay(self, session: Session, submission: RenderSubmission) -> RenderJob | None:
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
        return self.manager._job_from_record(job)

    def read_job(self, job_id: str) -> RenderJob | None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            return self.manager._job_from_record(record) if record is not None else None

    def cancel_requested(self, job_id: str) -> bool:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            return record is None or record.cancel_requested or record.status == "cancelled"

    def set_status(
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
        from .. import rendering as rendering_pkg

        with (rendering_pkg.session_scope() if transaction is None else nullcontext(transaction)) as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            deadline = record.request_data.get("renderBudgetDeadline")
            if status == "succeeded" and deadline and datetime.fromisoformat(deadline) <= datetime.now(UTC):
                status, message, manifest = "failed", _CANDIDATE_BUDGET_MESSAGE, None
                diagnostics = [_candidate_budget_issue()]
            values: dict[str, Any] = {"status": status, "message": message, "updated_at": datetime.now(UTC)}
            updated_data = dict(record.request_data or {})
            data_changed = False
            if diagnostics:
                updated_data["diagnostics"] = [issue.model_dump(by_alias=True, mode="json") for issue in diagnostics]
                data_changed = True
            if manifest is not None:
                values["artifact_path"] = manifest.artifact
                updated_data["manifest"] = manifest.model_dump(mode="json", by_alias=True)
                data_changed = True
            if stage is not None:
                updated_data["renderStage"] = stage
                data_changed = True
            if extra_metadata:
                updated_data.update(extra_metadata)
                data_changed = True
            if data_changed:
                values["request_data"] = updated_data
            states = ("running",) if stage is not None else ("queued",) if only_queued else ("queued", "running")
            session.execute(
                update(RenderJobRecord)
                .where(
                    RenderJobRecord.id == job_id,
                    RenderJobRecord.status.in_(states),
                    RenderJobRecord.cancel_requested.is_(False),
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            session.refresh(record)
            return self.manager._job_from_record(record)

    def begin_attempt(self, job_id: str) -> RenderJob | None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status not in {"queued", "running"} or record.cancel_requested:
                return None
            if recorded_audio_blocked(record.request_data, owner_id=record.owner_id, project_id=record.project_id, session=session):
                self.set_status(job_id, "failed", AUDIO_RENDER_UNAVAILABLE, transaction=session)
                session.execute(delete(RenderSlotRecord).where(RenderSlotRecord.id == job_id))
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
            if (
                record.owner_id is not None
                and not failed
                and self.manager.queue_mode == "worker"
                and _another_account_is_waiting(session, record)
            ):
                raise RenderAccountBusy  # The worker task retries in a few seconds; the waiting account goes first.
            if record.owner_id is not None and not failed:
                try:
                    reserve_render_slot(session, record.owner_id, job_id, self.manager.ceiling_seconds)
                except HTTPException as error:
                    failed, message = True, str(error.detail)
            changed = session.execute(
                update(RenderJobRecord)
                .where(
                    RenderJobRecord.id == job_id,
                    RenderJobRecord.status.in_(("queued", "running")),
                    RenderJobRecord.cancel_requested.is_(False),
                )
                .values(
                    status="failed" if failed else "running",
                    message=message,
                    updated_at=now,
                    request_data={
                        **metadata,
                        "renderStage": "preparing",
                        "renderAttempts": attempts if failed else attempts + 1,
                        "progress": None,
                    },
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            if not changed or failed:
                return None
            session.refresh(record)
            return self.manager._job_from_record(record)

    def publish_output(
        self,
        job_id: str,
        output_path: Path,
        manifest: ArtifactManifest,
        *,
        extra_metadata: dict[str, Any] | None = None,
        subtitles: dict[str, Path] | None = None,
    ) -> RenderJob | None:
        from .. import rendering as rendering_pkg
        from .finalizer import SUBTITLE_MEDIA_TYPES

        persisted: list[str] = []
        try:
            with rendering_pkg.session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return None
                if record.owner_id is not None:
                    subtitle_bytes = sum(path.stat().st_size for path in (subtitles or {}).values() if path.is_file())
                    ensure_storage_space(session, record.owner_id, manifest.verification.size_bytes + subtitle_bytes)
                session.refresh(record, with_for_update=True)
                if record.cancel_requested or record.status != "running":
                    return self.manager._job_from_record(record)
                deadline = record.request_data.get("renderBudgetDeadline")
                if deadline and datetime.fromisoformat(deadline) <= datetime.now(UTC):
                    raise CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
                artifact = self.manager.artifact_store.persist_file(output_path, f"renders/{job_id}/output.mp4")
                persisted.append(artifact)
                published = manifest.model_copy(update={"artifact": artifact})
                manifest_path = output_path.with_name("manifest.json")
                rendering_pkg.atomic_json(manifest_path, published.model_dump_json(by_alias=True, indent=2).encode())
                persisted.append(
                    self.manager.artifact_store.persist_file(manifest_path, f"renders/{job_id}/manifest.json", "application/json")
                )
                metadata = dict(extra_metadata or {})
                subtitle_locations: dict[str, str] = {}
                for ext, path in sorted((subtitles or {}).items()):
                    if ext not in SUBTITLE_MEDIA_TYPES or not path.is_file():
                        continue
                    location = self.manager.artifact_store.persist_file(
                        path, f"renders/{job_id}/subtitles.{ext}", SUBTITLE_MEDIA_TYPES[ext]
                    )
                    persisted.append(location)
                    subtitle_locations[ext] = location
                if subtitle_locations:
                    metadata.update(hasSubtitles=True, subtitleLocations=subtitle_locations)
                completed = self.manager._set_status(
                    job_id,
                    "succeeded",
                    "Render completed and the MP4 artifact was verified.",
                    manifest=published,
                    extra_metadata=metadata or None,
                    transaction=session,
                )
                if completed is None or completed.status != "succeeded":
                    raise CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
                return completed
        except Exception:
            for location in persisted:
                try:
                    self.manager.artifact_store.delete(location)
                except Exception:
                    _logger.warning("Could not clean up an unpublished render artifact for %s", job_id)
            raise

    def manifest(self, job_id: str) -> ArtifactManifest | None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status != "succeeded":
                return None
            payload = (record.request_data or {}).get("manifest")
            return ArtifactManifest.model_validate(payload) if payload else None

    def for_project(self, project_id: str, *, limit: int = PAGE_SIZE, before: Boundary | None = None) -> list[RenderJob]:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            return list_history(session, project_id, limit=limit, before=before)

    def logs(self, job_id: str) -> str | None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None:
                return None
            location = record.logs_path
        path = self.manager.artifact_store.local_path(location)
        if path is not None:
            return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        try:
            return self.manager.artifact_store.read_text(location)
        except Exception:
            return None

    def artifact_location(self, job_id: str) -> str | None:
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status != "succeeded":
                return None
            location = record.artifact_path or str(self.manager._job_dir(job_id) / "output.mp4")
        path = self.manager.artifact_store.local_path(location)
        if path is not None:
            return location if path.is_file() else None
        return location

    def subtitle_location(self, job_id: str, ext: str) -> str | None:
        """Where a completed job's caption track is stored (ArtifactStore location), or None when it has none.

        Jobs published before captions moved into the ArtifactStore kept them only in the local job directory.
        """
        from .. import rendering as rendering_pkg

        with rendering_pkg.session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            if record is None or record.status != "succeeded":
                return None
            metadata = record.request_data or {}
            stored = metadata.get("subtitleLocations") or {}
            location = stored.get(ext) if isinstance(stored, dict) else None
            legacy = bool(metadata.get("hasSubtitles"))
        if location:
            path = self.manager.artifact_store.local_path(location)
            if path is None or path.is_file():
                return location
        if legacy:
            fallback = self.manager._job_dir(job_id) / f"subtitles.{ext}"
            if fallback.is_file():
                return str(fallback)
        return None

    def queued_ahead(self, job_id: str) -> int | None:
        """How many renders, from any account, are queued or running ahead of this queued one."""
        from .. import rendering as rendering_pkg

        token = account_id.set(None)  # Count every account's work; only the number leaves this method.
        try:
            with rendering_pkg.session_scope() as session:
                created = session.scalar(
                    select(RenderJobRecord.created_at).where(RenderJobRecord.id == job_id, RenderJobRecord.status == "queued")
                )
                if created is None:
                    return None
                return (
                    session.scalar(
                        select(func.count())
                        .select_from(RenderJobRecord)
                        .where(RenderJobRecord.status.in_(("queued", "running")), RenderJobRecord.created_at < created)
                    )
                    or 0
                )
        finally:
            account_id.reset(token)

    def cancel(self, job_id: str) -> RenderJob | None:
        from .. import rendering as rendering_pkg

        task_id: str | None = None
        with self.manager.lock:
            active = self.manager.active.get(job_id)
            with rendering_pkg.session_scope() as session:
                changed = session.execute(
                    update(RenderJobRecord)
                    .where(RenderJobRecord.id == job_id, RenderJobRecord.status.in_(("queued", "running")))
                    .values(cancel_requested=True, status="cancelled", message="Cancellation requested.", updated_at=datetime.now(UTC))
                ).rowcount
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return None
                if changed:
                    task_id = record.task_id
                    if (
                        self.manager.queue_mode == "remote"
                        or (record.request_data or {}).get("executionTarget") == "remote"
                    ) and (record.request_data or {}).get("remoteJobId"):
                        record.request_data = {**record.request_data, "remoteCancelPending": True}
                    if active is not None:
                        active.cancelled.set()
                        if active.future and active.future.cancel():
                            record.message = "Render cancelled before it started."
                            self.manager.active.pop(job_id, None)
                response = self.manager._job_from_record(record)
        if changed:
            # Only a committed transition can release a slot or require remote cancel forwarding.
            self.manager.recovery_wakeup.notify()
        if task_id and self.manager.queue_mode == "celery":
            try:
                from ..celery_app import celery_app

                celery_app.control.revoke(task_id, terminate=False)
            except Exception:
                # The worker also polls the durable cancel_requested flag.
                pass
        return response

    def delete(self, job_id: str) -> bool:
        """Delete a finished render and everything it stored; False when the caller cannot see it."""
        from .. import rendering as rendering_pkg

        with self.manager.lock:
            with rendering_pkg.session_scope() as session:
                record = session.get(RenderJobRecord, job_id)
                if record is None:
                    return False
                if record.status in {"queued", "running"} or job_id in self.manager.active:
                    raise RenderStillActive("Cancel this render and wait for it to stop before deleting it.")
                locations = [location for location in (record.artifact_path, record.logs_path) if location]
                if record.artifact_path and record.artifact_path.endswith("/output.mp4"):
                    locations.append(f"{record.artifact_path.removesuffix('/output.mp4')}/manifest.json")
                subtitle_locations = (record.request_data or {}).get("subtitleLocations") or {}
                if isinstance(subtitle_locations, dict):
                    locations.extend(str(location) for location in subtitle_locations.values() if location)
                session.delete(record)
        for location in dict.fromkeys(locations):
            if self.manager.artifact_store.local_path(location) is not None:
                continue  # Local files live in the job directory removed below.
            try:
                self.manager.artifact_store.delete(location)
            except Exception:
                _logger.warning("Could not delete a stored file of deleted render %s", job_id)
        job_dir = self.manager._job_dir(job_id)
        if job_dir.is_dir() and not job_dir.is_symlink() and job_dir.resolve().parent == self.manager.root.resolve():
            shutil.rmtree(job_dir, ignore_errors=True)
        return True
