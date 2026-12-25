"""Account registration, password rotation, session revocation, and cascading deletion."""
from __future__ import annotations

import hmac
import re
import secrets
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, select

from .. import api_support
from ..account_context import account_id
from ..browser_sessions import SESSION_AGE, _digest, normalize_username, password_hash
from ..config import get_settings
from ..db import session_scope
from ..models import (
    AccountRecord,
    BrowserSessionRecord,
    ProjectRecord,
    ProjectRevisionRecord,
    ProposalRunRecord,
    RenderJobRecord,
    SavedComponentRecord,
)
from ..rendering.reuse import CACHE_FOLDERS
from ..services.assets import remove_project_files
from ..storage import data_root, delete_project

_USERNAME = re.compile(r"[a-z0-9][a-z0-9_.@+-]{2,79}")


class WrongPassword(ValueError):
    pass


def self_signup_enabled() -> bool:
    return get_settings().hosted.self_signup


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


def _new_session(session, account: str) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        BrowserSessionRecord(
            token_hash=_digest(token),
            account_id=account,
            expires_at=datetime.now(UTC) + SESSION_AGE,
        )
    )
    return token


def sign_up(username: str, password: str) -> tuple[AccountRecord, str]:
    """Self-service registration; callers check self_signup_enabled() first."""
    username, password = validate_username(username), validate_password(password)
    with session_scope() as session:
        account = AccountRecord(
            id=str(uuid4()),
            username=username,
            password_hash=password_hash(password),
            created_at=datetime.now(UTC),
            disabled=False,
        )
        session.add(account)
        session.flush()
        return account, _new_session(session, account.id)


def _revoke(session, account: str, keep: str | None = None) -> int:
    query = delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == account)
    if keep:
        query = query.where(BrowserSessionRecord.token_hash != _digest(keep))
    return session.execute(query).rowcount


def change_password(account: str, current_session: str | None, current: str, new: str) -> int:
    """Change the password after re-entering the current one; every other session is signed out."""
    validate_password(new)
    with session_scope() as session:
        record = session.get(AccountRecord, account)
        if record is None or not verify_password(record.password_hash, current):
            raise WrongPassword("The current password is incorrect.")
        record.password_hash = password_hash(new)
        return _revoke(session, account, keep=current_session)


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


def delete_account(owner: str) -> bool:
    """Delete the account and everything it owns: files first, then rows, then the account and its sessions.

    Safe to retry: a partial run leaves the account in place, and every step skips what is already gone. Raises
    RenderStillActive while a cancelled render is still stopping.
    """
    from ..rendering import RenderStillActive
    from ..retrieval.knowledge import knowledge_index

    with session_scope() as session:
        if session.get(AccountRecord, owner) is None:
            return False
        # Sign out first so nothing new is written while data is removed.
        session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == owner))
        jobs = session.execute(
            select(RenderJobRecord.id, RenderJobRecord.status).where(RenderJobRecord.owner_id == owner)
        ).all()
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
    _remove_render_caches(owner)
    knowledge_index.reload()
    return True


def _remove_render_caches(owner: str) -> None:
    """Cached renders of the account's scenes live under <cache>/<account id>; remove them too."""
    for name in CACHE_FOLDERS:
        root = (data_root() / name).resolve()
        cache = root / owner
        if cache.is_dir() and not cache.is_symlink() and cache.resolve().parent == root:
            shutil.rmtree(cache, ignore_errors=True)
