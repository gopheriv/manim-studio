"""Retention sweep for a hosted stack: keep what people can download, bound everything else.

Run daily inside the API container (`python -m app.retention`; `--dry-run` only reports). Without an account in
context it sees every account, like the render worker. Policy, with defaults:

- Verified MP4s and their manifests stay until their owner deletes them; they count against storage quota.
- Failed or cancelled renders hold no MP4; their records, logs and sources go after 30 days.
- Render folders and uploaded files that no record points to (an interrupted publish or upload) go after 1 day.
- Data exports go after 1 hour, temporary upload files after 1 day, and the render caches of deleted accounts at once.
- Expired sessions go at once. Used or expired invite and reset links, and render-retry keys, go after 7–30 days.
- Finished AI proposal runs, which include prompts, go after 90 days; usage counters after 400 days.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select

from . import api_support
from .db import session_scope
from .models import (
    AccountRecord,
    AccountTokenRecord,
    BrowserSessionRecord,
    DailyUsageRecord,
    ProjectRecord,
    ProposalRunRecord,
    RenderJobRecord,
    RenderSlotRecord,
    RenderSubmissionRecord,
)
from .proposal_runs import _ACTIVE as ACTIVE_RUN_STATES
from .rendering import RenderStillActive
from .rendering.reuse import CACHE_FOLDERS
from .storage import data_root

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _days(name: str, default: float) -> timedelta:
    value = float(os.environ.get(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive.")
    return timedelta(days=value)


def _older_than(path: Path, age: timedelta, now: float) -> bool:
    try:
        return now - path.stat().st_mtime > age.total_seconds()
    except OSError:
        return False


def _remove(path: Path, root: Path, dry_run: bool) -> bool:
    """Delete a file or directory that is really inside root; never follow a link out of it."""
    try:
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or path.resolve() == root.resolve():
            return False
    except OSError:
        return False
    if not dry_run:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    return True


def sweep(*, dry_run: bool = False, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    clock = now.timestamp()
    counts: dict[str, int] = {}
    root = data_root()
    manager = api_support.render_manager

    # Failed and cancelled renders: no MP4, so nothing a person can download.
    failed_cutoff = now - _days("MANIM_STUDIO_FAILED_RENDER_RETENTION_DAYS", 30)
    with session_scope() as session:
        stale = session.scalars(select(RenderJobRecord.id).where(
            RenderJobRecord.status.in_(("failed", "cancelled")), RenderJobRecord.updated_at < failed_cutoff)).all()
    removed = 0
    for job_id in stale:
        try:
            removed += dry_run or manager.delete(job_id)
        except RenderStillActive:
            continue
    counts["failedRenders"] = removed

    # Render folders with no record: a publish or deletion interrupted between the database and the disk.
    with session_scope() as session:
        known = set(session.scalars(select(RenderJobRecord.id)).all())
    renders = root / "renders"
    counts["orphanRenderFolders"] = sum(
        _remove(folder, renders, dry_run) for folder in (renders.iterdir() if renders.is_dir() else ())
        if _UUID.fullmatch(folder.name) and folder.name not in known and _older_than(folder, timedelta(days=1), clock))

    # Uploaded files that no project lists: an upload interrupted after storing the file.
    with session_scope() as session:
        referenced: dict[str, set[str]] = {}
        for project_id, document in session.execute(select(ProjectRecord.id, ProjectRecord.document)):
            referenced[project_id] = {asset.get("id") for asset in document.get("assets", [])}
    orphan_assets = 0
    projects = root / "projects"
    for assets in (list(projects.glob("*/assets")) if projects.is_dir() else []):
        project_id = assets.parent.name
        for asset in assets.iterdir():
            if (_UUID.fullmatch(asset.name) and asset.name not in referenced.get(project_id, set())
                    and _older_than(asset, timedelta(days=1), clock)):
                orphan_assets += _remove(asset, projects, dry_run)
        if not dry_run:  # Deleting the last upload leaves empty folders behind.
            for folder in (assets, assets.parent):
                try:
                    folder.rmdir()
                except OSError:
                    break
    counts["orphanUploads"] = orphan_assets

    exports = root / "exports"
    counts["exports"] = sum(_remove(item, exports, dry_run) for item in (exports.glob("*.zip") if exports.is_dir() else ())
                            if _older_than(item, timedelta(hours=1), clock))
    scratch = Path(tempfile.gettempdir())
    counts["temporaryUploads"] = sum(_remove(item, scratch, dry_run) for item in scratch.glob("manim-studio-asset-*")
                                     if _older_than(item, timedelta(days=1), clock))

    with session_scope() as session:
        accounts = set(session.scalars(select(AccountRecord.id)).all())
    counts["deletedAccountPreviews"] = sum(
        _remove(folder, cache, dry_run) for cache in (root / name for name in CACHE_FOLDERS) if cache.is_dir()
        for folder in cache.iterdir() if _UUID.fullmatch(folder.name) and folder.name not in accounts)

    link_cutoff = now - _days("MANIM_STUDIO_LINK_RETENTION_DAYS", 30)
    run_cutoff = now - _days("MANIM_STUDIO_AI_RUN_RETENTION_DAYS", 90)
    usage_cutoff: date = (now - _days("MANIM_STUDIO_USAGE_RETENTION_DAYS", 400)).date()
    retry_cutoff = now - timedelta(days=7)
    statements = {
        "expiredSessions": delete(BrowserSessionRecord).where(BrowserSessionRecord.expires_at <= now),
        "oldLinks": delete(AccountTokenRecord).where(AccountTokenRecord.expires_at < link_cutoff),
        "expiredRenderSlots": delete(RenderSlotRecord).where(RenderSlotRecord.expires_at <= now),
        "finishedAiRuns": delete(ProposalRunRecord).where(ProposalRunRecord.status.not_in(ACTIVE_RUN_STATES),
                                                          ProposalRunRecord.updated_at < run_cutoff),
        "usageDays": delete(DailyUsageRecord).where(DailyUsageRecord.day < usage_cutoff),
        "renderRetryKeys": delete(RenderSubmissionRecord).where(RenderSubmissionRecord.job_id.in_(
            select(RenderJobRecord.id).where(RenderJobRecord.created_at < retry_cutoff))),
    }
    with session_scope() as session:
        for name, statement in statements.items():
            if dry_run:
                counted = select(statement.table).where(statement.whereclause).subquery()
                counts[name] = session.scalar(select(func.count()).select_from(counted)) or 0
            else:
                counts[name] = session.execute(statement).rowcount
        if dry_run:
            session.rollback()
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="report what would be removed without removing it")
    args = parser.parse_args()
    started = time.monotonic()
    counts = sweep(dry_run=args.dry_run)
    print(json.dumps({"dryRun": args.dry_run, "removed": counts, "seconds": round(time.monotonic() - started, 2)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
