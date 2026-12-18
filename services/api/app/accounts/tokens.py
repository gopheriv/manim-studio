"""Single-use expiring invite and password-reset link tokens (SHA-256 stored only)."""
from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, select, update

from ..browser_sessions import SESSION_AGE, _digest, normalize_username, password_hash, public_origin
from ..db import session_scope
from ..models import AccountRecord, AccountTokenRecord, BrowserSessionRecord
from .lifecycle import validate_password, validate_username

INVITE = "invite"
RESET = "reset"
INVITE_LIFETIME = timedelta(days=7)
RESET_LIFETIME = timedelta(hours=24)
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class LinkInvalid(ValueError):
    """The link token is unknown, expired, already used, or for a disabled account."""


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
    session.execute(
        update(AccountTokenRecord)
        .where(
            AccountTokenRecord.account_id == account,
            AccountTokenRecord.purpose == purpose,
            AccountTokenRecord.used_at.is_(None),
        )
        .values(used_at=now)
    )
    token = secrets.token_urlsafe(32)
    session.add(
        AccountTokenRecord(
            token_hash=_digest(token),
            account_id=account,
            purpose=purpose,
            created_at=now,
            expires_at=now + lifetime,
            used_at=None,
        )
    )
    return token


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


def invite(username: str, lifetime: timedelta = INVITE_LIFETIME) -> tuple[str, str]:
    """Create an account nobody can sign in to until its invite link sets a password. Returns (account id, token)."""
    username = validate_username(username)
    with session_scope() as session:
        account = AccountRecord(
            id=str(uuid4()),
            username=username,
            created_at=datetime.now(UTC),
            disabled=False,
            password_hash=password_hash(secrets.token_urlsafe(48)),
        )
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


def redeem(token: str, password: str) -> tuple[AccountRecord, str]:
    """Set a password from an invite or reset link, sign out every other session, and sign in. Single use."""
    validate_password(password)
    if not _TOKEN.fullmatch(token or ""):
        raise LinkInvalid
    now = datetime.now(UTC)
    with session_scope() as session:
        record = session.scalar(
            select(AccountTokenRecord).where(AccountTokenRecord.token_hash == _digest(token)).with_for_update()
        )
        account = session.get(AccountRecord, record.account_id) if record else None
        expires_at = (
            record.expires_at
            if record and record.expires_at.tzinfo
            else (record.expires_at.replace(tzinfo=UTC) if record else None)
        )
        if record is None or record.used_at is not None or expires_at <= now or account is None or account.disabled:
            raise LinkInvalid
        account.password_hash = password_hash(password)
        session.execute(
            update(AccountTokenRecord)
            .where(AccountTokenRecord.account_id == account.id, AccountTokenRecord.used_at.is_(None))
            .values(used_at=now)
        )
        session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.account_id == account.id))
        return account, _new_session(session, account.id)
