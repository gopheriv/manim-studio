"""Account lifecycle beyond sign-in for the invite-only beta.

- Operators invite people and issue password resets as single-use, expiring links; the person sets their own password.
- Signed-in people change their password, sign out everywhere, download all of their data, and delete their account.
- Self-service registration exists only behind MANIM_STUDIO_SELF_SIGNUP, which defaults to off.

Link tokens travel in the URL fragment (#invite=… / #reset=…), so proxies and access logs never see them, and only
their SHA-256 is stored.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import shutil
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, select, update

from . import api_support
from .account_context import account_id
from .browser_sessions import SESSION_AGE, _digest, normalize_username, password_hash, public_origin
from .db import session_scope
from .models import (
    AccountRecord,
    AccountTokenRecord,
    BrowserSessionRecord,
    ProjectRecord,
    ProjectRevisionRecord,
    ProposalRunRecord,
    RenderJobRecord,
    SavedComponentRecord,
)
from .storage import data_root

_logger = logging.getLogger(__name__)

INVITE = "invite"
RESET = "reset"
INVITE_LIFETIME = timedelta(days=7)
RESET_LIFETIME = timedelta(hours=24)
_USERNAME = re.compile(r"[a-z0-9][a-z0-9_.@+-]{2,79}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_exports = threading.BoundedSemaphore(2)


class LinkInvalid(ValueError):
    """The link token is unknown, expired, already used, or for a disabled account."""


class WrongPassword(ValueError):
    pass


def self_signup_enabled() -> bool:
    return os.environ.get("MANIM_STUDIO_SELF_SIGNUP", "false").strip().lower() in {"1", "true", "yes"}


def validate_username(username: str) -> str:
    normalized = normalize_username(username)
    if not _USERNAME.fullmatch(normalized):
        raise ValueError("Enter a 3–80 character username using letters, numbers, or _.@+-.")
    return normalized


def validate_password(password: str) -> str:
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a password of 12–256 characters.")
    return password


def verify_password(stored: str, password: str) -> bool:
    try:
        salt = bytes.fromhex(stored.split(":", 1)[0])
    except ValueError:
        return False
    return hmac.compare_digest(password_hash(password, salt), stored)


def link_for(token: str, purpose: str) -> str:
    """The URL to send the person; the token stays in the fragment, which browsers never send to the server."""
    try:
        origin = public_origin()
    except ValueError:
        origin = ""
    return f"{origin}/#{purpose}={token}"


def _issue(session, account: str, purpose: str, lifetime: timedelta) -> str:
    now = datetime.now(UTC)
    # A new link replaces any unused link of the same kind.
    session.execute(update(AccountTokenRecord).where(AccountTokenRecord.account_id == account, AccountTokenRecord.purpose == purpose,
                                                     AccountTokenRecord.used_at.is_(None)).values(used_at=now))
    token = secrets.token_urlsafe(32)
    session.add(AccountTokenRecord(token_hash=_digest(token), account_id=account, purpose=purpose, created_at=now,
                                   expires_at=now + lifetime, used_at=None))
    return token


def invite(username: str, lifetime: timedelta = INVITE_LIFETIME) -> tuple[str, str]:
    """Create an account nobody can sign in to until its invite link sets a password. Returns (account id, token)."""
    username = validate_username(username)
    with session_scope() as session:
        account = AccountRecord(id=str(uuid4()), username=username, created_at=datetime.now(UTC), disabled=False,
                                password_hash=password_hash(secrets.token_urlsafe(48)))
        session.add(account)
        session.flush()
        return account.id, _issue(session, account.id, INVITE, lifetime)


def issue_reset(username: str, lifetime: timedelta = RESET_LIFETIME) -> str:
    """A password-reset link for an existing, enabled account (account recovery through the operator)."""
    with session_scope() as session:
        account = session.scalar(select(AccountRecord).where(AccountRecord.username == normalize_username(username)))
        if account is None:
            raise ValueError("Account not found.")
        if account.disabled:
            raise ValueError("Enable the account before issuing a reset link.")
        return _issue(session, account.id, RESET, lifetime)


def _new_session(session, account: str) -> str:
    token = secrets.token_urlsafe(32)
    session.add(BrowserSessionRecord(token_hash=_digest(token), account_id=account, expires_at=datetime.now(UTC) + SESSION_AGE))
    return token


def redeem(token: str, password: str) -> tuple[AccountRecord, str]:
    """Set a password from an invite or reset link, sign out every other session, and sign in. Single use."""
    validate_password(password)
    if not _TOKEN.fullmatch(token or ""):
        raise LinkInvalid
    now = datetime.now(UTC)
    with session_scope() as session:
        record = session.scalar(select(AccountTokenRecord).where(AccountTokenRecord.token_hash == _digest(token)).with_for_update())
        account = session.get(AccountRecord, record.account_id) if record else None
        expires_at = record.expires_at if record and record.expires_at.tzinfo else (
            record.expires_at.replace(tzinfo=UTC) if record else None)
        if record is None or record.used_at is not None or expires_at <= now or account is None or account.disabled:
            raise LinkInvalid
        account.password_hash = password_hash(password)
        session.execute(update(AccountTokenRecord).where(AccountTokenRecord.account_id == account.id,
                                                         AccountTokenRecord.used_at.is_(None)).values(used_at=now))
        session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == account.id))
        return account, _new_session(session, account.id)


def sign_up(username: str, password: str) -> tuple[AccountRecord, str]:
    """Self-service registration; callers check self_signup_enabled() first."""
    username, password = validate_username(username), validate_password(password)
    with session_scope() as session:
        account = AccountRecord(id=str(uuid4()), username=username, password_hash=password_hash(password),
                                created_at=datetime.now(UTC), disabled=False)
        session.add(account)
        session.flush()
        return account, _new_session(session, account.id)


def change_password(account: str, current_session: str | None, current: str, new: str) -> int:
    """Change the password after re-entering the current one; every other session is signed out."""
    validate_password(new)
    with session_scope() as session:
        record = session.get(AccountRecord, account)
        if record is None or not verify_password(record.password_hash, current):
            raise WrongPassword("The current password is incorrect.")
        record.password_hash = password_hash(new)
        return _revoke(session, account, keep=current_session)


def _revoke(session, account: str, keep: str | None = None) -> int:
    query = delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == account)
    if keep:
        query = query.where(BrowserSessionRecord.token_hash != _digest(keep))
    return session.execute(query).rowcount


def revoke_sessions(account: str, keep: str | None = None) -> int:
    with session_scope() as session:
        return _revoke(session, account, keep)


def account_by_username(username: str) -> AccountRecord:
    with session_scope() as session:
        account = session.scalar(select(AccountRecord).where(AccountRecord.username == normalize_username(username)))
        if account is None:
            raise ValueError("Account not found.")
        return account


@contextmanager
def _as(owner: str) -> Iterator[None]:
    """Scope storage helpers to one account, as the browser session middleware does for requests."""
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
    archive.writestr(name, json.dumps(payload, indent=2, ensure_ascii=False, default=str), compress_type=zipfile.ZIP_DEFLATED)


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


class ExportBusy(RuntimeError):
    pass


def export_account(owner: str) -> Path:
    """Write everything the account owns to a ZIP and return its path; the caller deletes it after sending."""
    if not _exports.acquire(blocking=False):
        raise ExportBusy("Another data export is being prepared. Try again in a minute.")
    try:
        path = _exports_dir() / f"{uuid4().hex}.zip"
        try:
            _write_export(owner, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path
    finally:
        _exports.release()


def _write_export(owner: str, path: Path) -> None:
    from .schemas import ProjectDocument

    with session_scope() as session, _as(owner):
        account = session.get(AccountRecord, owner)
        projects = session.scalars(select(ProjectRecord).where(ProjectRecord.owner_id == owner)).all()
        revisions = session.scalars(select(ProjectRevisionRecord).where(ProjectRevisionRecord.owner_id == owner)).all()
        renders = session.scalars(select(RenderJobRecord).where(RenderJobRecord.owner_id == owner)).all()
        templates = session.scalars(select(SavedComponentRecord).where(SavedComponentRecord.owner_id == owner)).all()
        runs = session.scalars(select(ProposalRunRecord).where(ProposalRunRecord.owner_id == owner)).all()
        with zipfile.ZipFile(path, "w", allowZip64=True) as archive:
            _json(archive, "account.json", {"id": account.id, "username": account.username, "createdAt": account.created_at,
                                            "exportedAt": datetime.now(UTC)})
            archive.writestr("README.txt", "Manim Studio data export.\n\nprojects/<id>/project.json: each project with its scenes, "
                             "graphs and timelines; revisions.json: saved scene revisions; assets/: uploaded files.\n"
                             "renders/<id>/render.json: render details and manifest; output.mp4 and render.log when stored.\n"
                             "templates/: saved graph components. ai-runs/: AI proposal runs.\n")
            for record in projects:
                document = ProjectDocument.model_validate(record.document)
                folder = f"projects/{record.id}"
                _json(archive, f"{folder}/project.json", document.model_dump(mode="json", by_alias=True))
                for asset in document.assets:
                    _copy_stored(archive, asset.location, f"{folder}/assets/{asset.id}-{_safe_name(asset.name)}")
            by_project: dict[str, list[dict]] = {}
            for revision in revisions:
                by_project.setdefault(revision.project_id, []).append(
                    {column.name: getattr(revision, column.name) for column in revision.__table__.columns})
            for project_id, entries in by_project.items():
                _json(archive, f"projects/{project_id}/revisions.json", entries)
            for job in renders:
                folder = f"renders/{job.id}"
                _json(archive, f"{folder}/render.json", {"id": job.id, "projectId": job.project_id, "status": job.status,
                                                         "quality": job.quality, "createdAt": job.created_at,
                                                         "message": job.message, "request": job.request_data})
                _copy_stored(archive, job.artifact_path, f"{folder}/output.mp4")
                _copy_stored(archive, job.logs_path, f"{folder}/render.log")
            for template in templates:
                _json(archive, f"templates/{template.id}.json",
                      {column.name: getattr(template, column.name) for column in template.__table__.columns})
            for run in runs:
                _json(archive, f"ai-runs/{run.id}.json", {column.name: getattr(run, column.name) for column in run.__table__.columns})


def delete_account(owner: str) -> bool:
    """Delete the account and everything it owns: files first, then rows, then the account and its sessions.

    Safe to retry: a partial run leaves the account in place, and every step skips what is already gone. Raises
    RenderStillActive while a cancelled render is still stopping.
    """
    from .rendering import RenderStillActive
    from .retrieval.knowledge import knowledge_index
    from .routers.projects import remove_project_files
    from .storage import delete_project

    with session_scope() as session:
        if session.get(AccountRecord, owner) is None:
            return False
        # Sign out first so nothing new is written while data is removed.
        session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == owner))
        jobs = session.execute(select(RenderJobRecord.id, RenderJobRecord.status).where(RenderJobRecord.owner_id == owner)).all()
        project_ids = session.scalars(select(ProjectRecord.id).where(ProjectRecord.owner_id == owner)).all()
    manager = api_support.render_manager
    with _as(owner):
        for job_id, status in jobs:
            if status in {"queued", "running"}:
                manager.cancel(job_id)
        still_stopping = False
        for job_id, _status in jobs:
            try:
                manager.delete(job_id)
            except RenderStillActive:
                still_stopping = True
        if still_stopping:
            raise RenderStillActive("A render is still stopping. Try deleting the account again in a minute.")
        for project_id in project_ids:
            delete_project(project_id, remove_assets=remove_project_files(project_id))
    with session_scope() as session:
        for model in (ProposalRunRecord, SavedComponentRecord, ProjectRevisionRecord):
            session.execute(delete(model).where(model.owner_id == owner))
        # Sessions, reset links, usage and render leases cascade with the account.
        session.execute(delete(AccountRecord).where(AccountRecord.id == owner))
    _remove_preview_cache(owner)
    knowledge_index.reload()
    return True


def _remove_preview_cache(owner: str) -> None:
    """Cached preview renders of the account's scenes live under previews/<account id>; remove them too."""
    root = (data_root() / "previews").resolve()
    cache = root / owner
    if cache.is_dir() and not cache.is_symlink() and cache.resolve().parent == root:
        shutil.rmtree(cache, ignore_errors=True)
