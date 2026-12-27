"""Invite-only browser authentication and request scoping."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .account_context import account_id, hosted_mode
from .config import get_settings
from .db import session_scope
from .models import AccountRecord, BrowserSessionRecord

COOKIE = "__Host-manim-studio"
SESSION_AGE = timedelta(hours=12)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_LOGIN = "/api/session/login"
_REDEEM = "/api/session/redeem"
_SIGNUP = "/api/session/signup"
# These create a session, so they cannot carry a CSRF token yet; the exact Origin check still applies.
_NO_SESSION_YET = {_LOGIN, _REDEEM, _SIGNUP}
# Health and readiness probes never look up a session: readiness must answer while the database is down.
_PROBES = {("GET", "/api/health"), ("GET", "/api/ready")}
_PUBLIC = {*_PROBES, ("GET", "/api/session"), ("POST", _LOGIN), ("POST", _REDEEM)}
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def _signup_enabled() -> bool:
    return get_settings().hosted.self_signup


def public_origin() -> str:
    value = get_settings().hosted.public_origin_raw
    origin = urlsplit(value)
    if origin.scheme != "https" or not origin.hostname or value != f"https://{origin.netloc}" or origin.username:
        raise ValueError("MANIM_STUDIO_PUBLIC_ORIGIN must be a single HTTPS origin without a path.")
    return value


def normalize_username(value: str) -> str:
    return value.strip().lower()


def password_hash(password: str, salt: bytes | None = None) -> str:
    salt = secrets.token_bytes(16) if salt is None else salt
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    return f"{salt.hex()}:{digest.hex()}"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def csrf_token(token: str) -> str:
    return hmac.digest(token.encode("ascii"), b"manim-studio/browser-csrf/v1", "sha256").hex()


def session_account(token: str | None) -> AccountRecord | None:
    if token is None or not _TOKEN_PATTERN.fullmatch(token):
        return None
    with session_scope() as session:
        return session.scalar(select(AccountRecord).join(BrowserSessionRecord).where(
            BrowserSessionRecord.token_hash == _digest(token), BrowserSessionRecord.expires_at > datetime.now(UTC),
            AccountRecord.disabled.is_(False),
        ))


def sign_in(username: str, password: str) -> tuple[AccountRecord, str] | None:
    now = datetime.now(UTC)
    with session_scope() as session:
        account = session.scalar(select(AccountRecord).where(AccountRecord.username == normalize_username(username)))
        # Run the same KDF for unknown usernames and require generic login errors.
        stored = account.password_hash if account else f"{'00' * 16}:{'00' * 32}"
        salt = bytes.fromhex(stored.split(":", 1)[0])
        matches = hmac.compare_digest(password_hash(password, salt), stored)
        if not matches or account is None or account.disabled:
            return None
        token = secrets.token_urlsafe(32)
        session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.expires_at <= now))
        session.add(BrowserSessionRecord(token_hash=_digest(token), account_id=account.id, expires_at=now + SESSION_AGE))
        return account, token


def sign_out(token: str | None) -> None:
    if token and _TOKEN_PATTERN.fullmatch(token):
        with session_scope() as session:
            session.execute(delete(BrowserSessionRecord).where(BrowserSessionRecord.token_hash == _digest(token)))


class BrowserSessions:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        if not hosted_mode():
            # There is no sign-in here, so a form on any other website could otherwise add files or start work.
            rejection = self._other_website(scope["method"], Headers(scope=scope))
            await (rejection or self.app)(scope, receive, send)
            return
        path = path.rstrip("/")
        method = scope["method"]
        request = Request(scope)
        token = request.cookies.get(COOKIE)
        account = None if (method, path) in _PROBES else await run_in_threadpool(session_account, token)

        async def private_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["cache-control"] = "private, no-store"
                headers.add_vary_header("Cookie")
            await send(message)

        rejection = self._reject(method, path, request.headers, account, token)
        if rejection is not None:
            await rejection(scope, receive, private_send)
            return
        request.state.account = account
        context = account_id.set(account.id if account else None)
        try:
            await self.app(scope, receive, private_send)
        finally:
            account_id.reset(context)

    @staticmethod
    def _other_website(method: str, headers: Headers) -> JSONResponse | None:
        """Browsers say where a request comes from. Programs do not send this header and are not affected."""
        if method in SAFE_METHODS or headers.get("sec-fetch-site") != "cross-site" or headers.get("origin") in get_settings().cors_origins:
            return None
        return JSONResponse({"detail": "Open Manim Studio at its own address and retry."}, status_code=403)

    @staticmethod
    def _reject(method: str, path: str, headers: Headers, account: AccountRecord | None,
                token: str | None) -> JSONResponse | None:
        if method not in SAFE_METHODS and headers.get("origin") != public_origin():
            return JSONResponse({"detail": "Open Manim Studio at its configured address and retry."}, status_code=403)
        if account is None and (method, path) not in _PUBLIC and not (path == _SIGNUP and _signup_enabled()):
            return JSONResponse({"detail": "Sign in to Manim Studio."}, status_code=401)
        if method not in SAFE_METHODS and path not in _NO_SESSION_YET:
            submitted = headers.get("x-csrf-token", "")
            if not token or not re.fullmatch(r"[0-9a-f]{64}", submitted) or not hmac.compare_digest(csrf_token(token), submitted):
                return JSONResponse({"detail": "Your session changed. Reload Manim Studio and retry."}, status_code=403)
        return None
