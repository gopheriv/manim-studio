from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


# Uvicorn sends these records to its error-log stream. Celery workers use
# their own root log handler when Uvicorn is absent.
logger = logging.getLogger("uvicorn.error.manim_studio")
_request_id: ContextVar[str | None] = ContextVar("telemetry_request_id", default=None)
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
Field = str | int | bool | None


def elapsed_ms(started: float) -> int:
    return round((monotonic() - started) * 1000)


def record(event: str, **fields: Field) -> None:
    """Write operational metadata. Callers supply only controlled labels and measurements."""
    if logger.isEnabledFor(logging.INFO):
        data = {"event": event, **fields}
        if request_id := _request_id.get():
            data["request_id"] = request_id
        logger.info("%s", json.dumps(data, separators=(",", ":")))


@contextmanager
def stage(name: str, **fields: Field) -> Iterator[dict[str, Field]]:
    started = monotonic()
    fields["outcome"] = "ok"
    try:
        yield fields
    except Exception as error:
        fields.update(outcome="error", error_type=type(error).__name__)
        raise
    finally:
        record("stage", stage=name, duration_ms=elapsed_ms(started), **fields)


def model_usage(provider: str, input_tokens: object, output_tokens: object) -> None:
    counts = {name: count for name, count in (("input_tokens", input_tokens), ("output_tokens", output_tokens))
              if type(count) is int and count >= 0}
    if counts:
        record("model_usage", provider=provider, **counts)


class RequestTelemetry:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        token = _request_id.set(request_id)
        started = monotonic()
        status = 500
        error_type = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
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
                record("http_request", route=route, method=method if method in _METHODS else "OTHER",
                       status=status, duration_ms=elapsed_ms(started),
                       error_type=error_type)
            finally:
                _request_id.reset(token)
