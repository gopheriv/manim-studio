"""ASGI telemetry correlation and defensive security-header middleware."""
from __future__ import annotations

from collections.abc import Iterable
from time import monotonic
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .logging import _request_id, elapsed_ms, record

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)
SECURITY_HEADERS_STR: dict[str, str] = {
    key.decode("ascii"): value.decode("ascii") for key, value in SECURITY_HEADERS
}


def apply_security_headers(headers: Iterable[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """Append defensive HTTP security headers without duplicating existing header names."""
    items = list(headers)
    present = {name.lower() for name, _ in items}
    for name, value in SECURITY_HEADERS:
        if name not in present:
            items.append((name, value))
    return items


class RequestTelemetry:
    """Attach server-generated X-Request-ID, record structured HTTP telemetry, and update Prometheus metrics."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        token = _request_id.set(request_id)
        started = monotonic()
        status = 500
        error_type = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                for name, value in SECURITY_HEADERS_STR.items():
                    if name not in headers:
                        headers[name] = value
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception as error:
            error_type = type(error).__name__
            raise
        finally:
            try:
                route = getattr(scope.get("route"), "path", "unmatched")
                method = scope["method"]
                record(
                    "http_request",
                    route=route,
                    method=method if method in _METHODS else "OTHER",
                    status=status,
                    duration_ms=elapsed_ms(started),
                    error_type=error_type,
                )
            finally:
                _request_id.reset(token)
