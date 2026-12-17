"""Structured logging, request correlation context, and operational telemetry events."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import monotonic

from .metrics import observe_telemetry_event

# Uvicorn sends these records to its error-log stream. Celery workers use
# their own root log handler when Uvicorn is absent.
logger = logging.getLogger("uvicorn.error.manim_studio")
_request_id: ContextVar[str | None] = ContextVar("telemetry_request_id", default=None)
Field = str | int | bool | None


def current_request_id() -> str | None:
    return _request_id.get()


@contextmanager
def bind_request_id(request_id: str | None) -> Iterator[None]:
    """Attach a correlation ID for background jobs, Celery tasks, or request handling."""
    token = _request_id.set(request_id)
    try:
        yield
    finally:
        _request_id.reset(token)


def elapsed_ms(started: float) -> int:
    return round((monotonic() - started) * 1000)


def record(event: str, **fields: Field) -> None:
    """Write operational metadata and update Prometheus metrics. Callers supply only controlled labels."""
    observe_telemetry_event(event, fields)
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
    counts = {
        name: count
        for name, count in (("input_tokens", input_tokens), ("output_tokens", output_tokens))
        if type(count) is int and count >= 0
    }
    if counts:
        record("model_usage", provider=provider, **counts)


class JsonLogFormatter(logging.Formatter):
    """Emit structured single-line JSON logs for production log aggregation."""

    def format(self, log_record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(log_record.created, tz=UTC).isoformat(),
            "level": log_record.levelname,
            "logger": log_record.name,
            "message": log_record.getMessage(),
        }
        if request_id := _request_id.get():
            payload["request_id"] = request_id
        if log_record.exc_info:
            payload["exception"] = self.formatException(log_record.exc_info)
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def configure_logging(*, log_format: str = "text", log_level: str = "INFO") -> None:
    """Apply structured JSON formatting to app loggers when configured (MANIM_STUDIO_LOG_FORMAT=json)."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    app_logger = logging.getLogger("app")
    app_logger.setLevel(level)
    if log_format != "json":
        return
    formatter = JsonLogFormatter()
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(formatter)
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "app"):
        target = logging.getLogger(name)
        for handler in target.handlers:
            handler.setFormatter(formatter)
