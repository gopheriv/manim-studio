"""Zero-dependency thread-safe Prometheus text exposition (version 0.0.4) metrics registry."""
from __future__ import annotations

import math
import threading
from collections.abc import Mapping

_HTTP_BUCKETS: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0)
_RENDER_BUCKETS: tuple[float, ...] = (0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 240.0, 600.0)
_STAGE_BUCKETS: tuple[float, ...] = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 5.0, 15.0, 60.0, 300.0)


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(names: tuple[str, ...], values: tuple[str, ...], extra: tuple[tuple[str, str], ...] = ()) -> str:
    pairs = [*zip(names, values, strict=True), *extra]
    if not pairs:
        return ""
    body = ",".join(f'{name}="{_escape_label(val)}"' for name, val in pairs)
    return f"{{{body}}}"


def _format_number(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return f"{value:g}"


class Counter:
    def __init__(self, name: str, help_text: str, label_names: tuple[str, ...] = ()) -> None:
        self.name = name
        self.help_text = help_text
        self.label_names = label_names
        self._lock = threading.Lock()
        self._values: dict[tuple[str, ...], float] = {}

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        key = tuple(str(labels.get(name, "")) for name in self.label_names)
        with self._lock:
            self._values[key] = self._values.get(key, 0.0) + amount

    def render(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help_text}", f"# TYPE {self.name} counter"]
        with self._lock:
            items = sorted(self._values.items())
        for values, total in items:
            lines.append(f"{self.name}{_format_labels(self.label_names, values)} {_format_number(total)}")
        return lines

    def reset(self) -> None:
        with self._lock:
            self._values.clear()


class Gauge:
    def __init__(self, name: str, help_text: str, label_names: tuple[str, ...] = ()) -> None:
        self.name = name
        self.help_text = help_text
        self.label_names = label_names
        self._lock = threading.Lock()
        self._values: dict[tuple[str, ...], float] = {}

    def set(self, value: float, **labels: str) -> None:
        key = tuple(str(labels.get(name, "")) for name in self.label_names)
        with self._lock:
            self._values[key] = float(value)

    def render(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help_text}", f"# TYPE {self.name} gauge"]
        with self._lock:
            items = sorted(self._values.items())
        for values, val in items:
            lines.append(f"{self.name}{_format_labels(self.label_names, values)} {_format_number(val)}")
        return lines

    def reset(self) -> None:
        with self._lock:
            self._values.clear()


class Histogram:
    def __init__(
        self,
        name: str,
        help_text: str,
        label_names: tuple[str, ...] = (),
        buckets: tuple[float, ...] = _HTTP_BUCKETS,
    ) -> None:
        self.name = name
        self.help_text = help_text
        self.label_names = label_names
        self.buckets = buckets
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, ...], list[int]] = {}
        self._sums: dict[tuple[str, ...], float] = {}
        self._totals: dict[tuple[str, ...], int] = {}

    def observe(self, value: float, **labels: str) -> None:
        if not math.isfinite(value) or value < 0:
            return
        key = tuple(str(labels.get(name, "")) for name in self.label_names)
        with self._lock:
            counts = self._counts.get(key)
            if counts is None:
                counts = [0] * len(self.buckets)
                self._counts[key] = counts
            for idx, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[idx] += 1
            self._sums[key] = self._sums.get(key, 0.0) + value
            self._totals[key] = self._totals.get(key, 0) + 1

    def render(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help_text}", f"# TYPE {self.name} histogram"]
        with self._lock:
            keys = sorted(self._totals)
            snapshot = [(key, list(self._counts[key]), self._sums[key], self._totals[key]) for key in keys]
        for values, counts, total_sum, total_count in snapshot:
            for bound, count in zip(self.buckets, counts, strict=True):
                lbl = _format_labels(self.label_names, values, (("le", _format_number(bound)),))
                lines.append(f"{self.name}_bucket{lbl} {count}")
            inf_lbl = _format_labels(self.label_names, values, (("le", "+Inf"),))
            lines.append(f"{self.name}_bucket{inf_lbl} {total_count}")
            base_lbl = _format_labels(self.label_names, values)
            lines.append(f"{self.name}_sum{base_lbl} {_format_number(total_sum)}")
            lines.append(f"{self.name}_count{base_lbl} {total_count}")
        return lines

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()
            self._sums.clear()
            self._totals.clear()


class MetricsRegistry:
    def __init__(self) -> None:
        self.http_requests = Counter(
            "manim_studio_http_requests_total",
            "Total HTTP requests handled by the Manim Studio API.",
            ("method", "route", "status"),
        )
        self.http_duration = Histogram(
            "manim_studio_http_request_duration_seconds",
            "HTTP request latency in seconds.",
            ("method", "route"),
            buckets=_HTTP_BUCKETS,
        )
        self.admission_rejections = Counter(
            "manim_studio_admission_rejections_total",
            "Requests rejected by admission controls (auth, rate limit, size, concurrency).",
            ("reason",),
        )
        self.renders = Counter(
            "manim_studio_renders_total",
            "Completed render attempts by terminal outcome.",
            ("outcome",),
        )
        self.render_duration = Histogram(
            "manim_studio_render_duration_seconds",
            "Total render attempt duration in seconds.",
            ("outcome",),
            buckets=_RENDER_BUCKETS,
        )
        self.preview_cache = Counter(
            "manim_studio_preview_cache_total",
            "Native preview cache lookups by hit/miss.",
            ("hit",),
        )
        self.ai_tokens = Counter(
            "manim_studio_ai_tokens_total",
            "LLM tokens reported by model providers.",
            ("provider", "direction"),
        )
        self.stage_duration = Histogram(
            "manim_studio_stage_duration_seconds",
            "Operational stage durations in seconds.",
            ("stage", "outcome"),
            buckets=_STAGE_BUCKETS,
        )
        self.active_renders = Gauge(
            "manim_studio_renders_active",
            "Number of locally supervised renders currently executing in this process.",
        )
        self.queue_age = Gauge(
            "manim_studio_render_queue_oldest_seconds",
            "How long the oldest queued render has waited, 0 when none is queued.",
        )
        self.rate_limiter_backend = Gauge(
            "manim_studio_rate_limiter_backend",
            "1 for the backend that counts rate-limited requests now: redis (shared) or local (each process on its own).",
            ("backend", "access"),
        )
        self.rate_limiter_degraded = Gauge(
            "manim_studio_rate_limiter_degraded_seconds",
            "How long this process has counted on its own although shared limits in Redis are configured.",
            ("access",),
        )

    def all_collectors(self) -> tuple[Counter | Gauge | Histogram, ...]:
        return (
            self.http_requests,
            self.http_duration,
            self.admission_rejections,
            self.renders,
            self.render_duration,
            self.preview_cache,
            self.ai_tokens,
            self.stage_duration,
            self.active_renders,
            self.queue_age,
            self.rate_limiter_backend,
            self.rate_limiter_degraded,
        )

    def render(self) -> str:
        lines: list[str] = []
        for collector in self.all_collectors():
            lines.extend(collector.render())
        return "\n".join(lines) + "\n"

    def reset(self) -> None:
        for collector in self.all_collectors():
            collector.reset()


registry = MetricsRegistry()


def observe_telemetry_event(event: str, fields: Mapping[str, object]) -> None:
    """Update Prometheus metrics from structured telemetry events without adding runtime overhead."""
    if event == "http_request":
        method = str(fields.get("method", "OTHER"))
        route = str(fields.get("route", "unmatched"))
        status = str(fields.get("status", 500))
        registry.http_requests.inc(method=method, route=route, status=status)
        if isinstance(duration_ms := fields.get("duration_ms"), (int, float)):
            registry.http_duration.observe(float(duration_ms) / 1000.0, method=method, route=route)
    elif event == "admission_rejected":
        registry.admission_rejections.inc(reason=str(fields.get("reason", "unknown")))
    elif event == "render_finished":
        outcome = str(fields.get("outcome", "unknown"))
        registry.renders.inc(outcome=outcome)
        if isinstance(duration_ms := fields.get("duration_ms"), (int, float)):
            registry.render_duration.observe(float(duration_ms) / 1000.0, outcome=outcome)
    elif event == "preview_cache":
        registry.preview_cache.inc(hit="true" if fields.get("hit") else "false")
    elif event == "model_usage":
        provider = str(fields.get("provider", "unknown"))
        if isinstance(inp := fields.get("input_tokens"), int) and inp > 0:
            registry.ai_tokens.inc(inp, provider=provider, direction="input")
        if isinstance(out := fields.get("output_tokens"), int) and out > 0:
            registry.ai_tokens.inc(out, provider=provider, direction="output")
    elif event == "stage":
        stage_name = str(fields.get("stage", "unknown"))
        outcome = str(fields.get("outcome", "ok"))
        if isinstance(duration_ms := fields.get("duration_ms"), (int, float)):
            registry.stage_duration.observe(float(duration_ms) / 1000.0, stage=stage_name, outcome=outcome)


def render_prometheus(*, active_renders: int | None = None, queue_age: float | None = None) -> str:
    if active_renders is not None:
        registry.active_renders.set(active_renders)
    # Without an answer from the database the age is unknown, which must not read as an empty queue.
    registry.queue_age.set(math.nan if queue_age is None else queue_age)
    return registry.render()
