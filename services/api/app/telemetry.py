"""Operational telemetry shim re-exporting from ``app.observability`` for backward compatibility."""
from __future__ import annotations

from .observability.logging import (
    Field,
    _request_id,
    bind_request_id,
    configure_logging,
    current_request_id,
    elapsed_ms,
    logger,
    model_usage,
    record,
    stage,
)
from .observability.metrics import registry, render_prometheus
from .observability.middleware import RequestTelemetry

__all__ = [
    "Field",
    "RequestTelemetry",
    "_request_id",
    "bind_request_id",
    "configure_logging",
    "current_request_id",
    "elapsed_ms",
    "logger",
    "model_usage",
    "record",
    "registry",
    "render_prometheus",
    "stage",
]
