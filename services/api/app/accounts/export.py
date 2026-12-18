"""Full-account portable ZIP export with concurrency bounding and stale-file cleanup."""
from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from .. import api_support
from ..account_context import account_id
from ..db import session_scope
from ..models import (
    AccountRecord,
    ProjectRecord,
    ProjectRevisionRecord,
    ProposalRunRecord,
    RenderJobRecord,
    SavedComponentRecord,
)
from ..storage import data_root

_logger = logging.getLogger(__name__)
_exports = threading.BoundedSemaphore(2)
_exports_lock = threading.Lock()
_active_exports: set[str] = set()


class ExportBusy(RuntimeError):
    pass


def _shim_attr(name: str, default: Any) -> Any:
    """Resolve test-monkeypatched symbols on ``app.account_lifecycle`` when imported."""
    shim = sys.modules.get("app.account_lifecycle")
    if shim is not None:
        return getattr(shim, name, default)
    return default


@contextmanager
def _as(owner: str) -> Iterator[None]:
    token = account_id.set(owner)
    try:
        yield
    finally:
        account_id.reset(token)


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")[:120] or "file"


def _copy_stored(archive: zipfile.ZipFile, location: str | None, name: str) -> bool:
    if not location:
        return False
    store = api_support.render_manager.artifact_store
    path = store.local_path(location)
    try:
        if path is not None:
            if not path.is_file():
                return False
            archive.write(path, name, compress_type=zipfile.ZIP_STORED)
            return True
        with store.open(location) as body, archive.open(name, "w", force_zip64=True) as target:
            shutil.copyfileobj(body, target, 1024 * 1024)
        return True
    except Exception:  # A missing object should not abort the rest of the export.
        _logger.warning("Could not add %s to an account export", name)
        return False


def _json(archive: zipfile.ZipFile, name: str, payload: object) -> None:
    archive.writestr(
        name,
        json.dumps(payload, indent=2, ensure_ascii=False, default=str),
        compress_type=zipfile.ZIP_DEFLATED,
    )


def _subtitle_locations(job: RenderJobRecord) -> list[tuple[str, str]]:
    """Stored caption tracks of a render: ArtifactStore locations, or the legacy job-directory copies."""
    metadata = job.request_data or {}
    stored = metadata.get("subtitleLocations")
    if isinstance(stored, dict) and stored:
        return [(ext, str(location)) for ext, location in sorted(stored.items()) if ext in {"srt", "vtt"} and location]
    if metadata.get("hasSubtitles"):
        job_dir = api_support.render_manager._job_dir(job.id)
        return [(ext, str(job_dir / f"subtitles.{ext}")) for ext in ("srt", "vtt")]
    return []


def _exports_dir() -> Path:
    directory = data_root() / "exports"
    directory.mkdir(parents=True, exist_ok=True)
    cutoff = datetime.now(UTC).timestamp() - 3600
    for stale in directory.glob("*.zip"):  # Exports are served once; drop any left by an interrupted download.
        try:
            if stale.stat().st_mtime < cutoff:
                stale.unlink()
        except OSError:
            pass
    return directory


def export_account(owner: str) -> Path:
    """Write everything the account owns to a ZIP and return its path; the caller deletes it after sending."""
    with _exports_lock:
        if owner in _active_exports:
            raise ExportBusy("A data export for this account is already in progress. Try again in a minute.")
        if not _exports.acquire(blocking=False):
            raise ExportBusy("Another data export is being prepared. Try again in a minute.")
        _active_exports.add(owner)
    try:
        path = _exports_dir() / f"{uuid4().hex}.zip"
        try:
            _shim_attr("_write_export", _write_export)(owner, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path
    finally:
        with _exports_lock:
            _active_exports.discard(owner)
        _exports.release()


def _write_export(owner: str, path: Path) -> None:
    from ..schemas import ProjectDocument

    scoped = _shim_attr("session_scope", session_scope)
    copy_stored = _shim_attr("_copy_stored", _copy_stored)

    with scoped() as session, _as(owner):
        account = session.get(AccountRecord, owner)
        if account is None:
            raise LookupError("Account not found.")
        account_snapshot = {
            "id": account.id,
            "username": account.username,
            "createdAt": account.created_at,
            "exportedAt": datetime.now(UTC),
        }
        projects = session.scalars(select(ProjectRecord).where(ProjectRecord.owner_id == owner)).all()
        revisions = session.scalars(select(ProjectRevisionRecord).where(ProjectRevisionRecord.owner_id == owner)).all()
        renders = session.scalars(select(RenderJobRecord).where(RenderJobRecord.owner_id == owner)).all()
        templates = session.scalars(select(SavedComponentRecord).where(SavedComponentRecord.owner_id == owner)).all()
        runs = session.scalars(select(ProposalRunRecord).where(ProposalRunRecord.owner_id == owner)).all()

        project_snapshots: list[tuple[str, dict[str, object], list[tuple[str, str]]]] = []
        for record in projects:
            document = ProjectDocument.model_validate(record.document)
            folder = f"projects/{record.id}"
            asset_entries = [
                (asset.location, f"{folder}/assets/{asset.id}-{_safe_name(asset.name)}")
                for asset in document.assets
            ]
            project_snapshots.append((folder, document.model_dump(mode="json", by_alias=True), asset_entries))

        revisions_by_project: dict[str, list[dict[str, object]]] = {}
        for revision in revisions:
            revisions_by_project.setdefault(revision.project_id, []).append(
                {column.name: getattr(revision, column.name) for column in revision.__table__.columns}
            )

        render_snapshots = [
            (
                job.id,
                {
                    "id": job.id,
                    "projectId": job.project_id,
                    "status": job.status,
                    "quality": job.quality,
                    "createdAt": job.created_at,
                    "message": job.message,
                    "request": job.request_data,
                },
                job.artifact_path,
                job.logs_path,
                _subtitle_locations(job),
            )
            for job in renders
        ]
        template_snapshots = [
            (template.id, {column.name: getattr(template, column.name) for column in template.__table__.columns})
            for template in templates
        ]
        run_snapshots = [
            (run.id, {column.name: getattr(run, column.name) for column in run.__table__.columns})
            for run in runs
        ]

    with zipfile.ZipFile(path, "w", allowZip64=True) as archive:
        _json(archive, "account.json", account_snapshot)
        archive.writestr(
            "README.txt",
            "Manim Studio data export.\n\nprojects/<id>/project.json: each project with its scenes, "
            "graphs and timelines; revisions.json: saved scene revisions; assets/: uploaded files.\n"
            "renders/<id>/render.json: render details and manifest; output.mp4, render.log and subtitles.srt/.vtt "
            "captions when stored.\n"
            "templates/: saved graph components. ai-runs/: AI proposal runs.\n",
        )
        for folder, payload, asset_entries in project_snapshots:
            _json(archive, f"{folder}/project.json", payload)
            for location, archive_name in asset_entries:
                copy_stored(archive, location, archive_name)
        for project_id, entries in revisions_by_project.items():
            _json(archive, f"projects/{project_id}/revisions.json", entries)
        for job_id, payload, artifact_path, logs_path, subtitle_locations in render_snapshots:
            folder = f"renders/{job_id}"
            _json(archive, f"{folder}/render.json", payload)
            copy_stored(archive, artifact_path, f"{folder}/output.mp4")
            copy_stored(archive, logs_path, f"{folder}/render.log")
            for ext, location in subtitle_locations:
                copy_stored(archive, location, f"{folder}/subtitles.{ext}")
        for template_id, payload in template_snapshots:
            _json(archive, f"templates/{template_id}.json", payload)
        for run_id, payload in run_snapshots:
            _json(archive, f"ai-runs/{run_id}.json", payload)
