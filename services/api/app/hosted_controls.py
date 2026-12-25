"""Request admission controls for API deployments shared beyond one trusted user.

Local development keeps its existing behavior: only the request-size cap and security headers
are active by default. A deployment can add a shared bearer token and per-client rate limits
for expensive render and model routes through environment variables, optionally backed by Redis
for multi-worker deployments (MANIM_STUDIO_REDIS_RATE_LIMITS=true).
"""
from __future__ import annotations

import hmac
import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .account_context import hosted_mode
from .config import get_settings, parse_positive_int_env
from .observability.middleware import apply_security_headers
from .telemetry import record, registry

_logger = logging.getLogger(__name__)

DEFAULT_MAX_REQUEST_BYTES = 8 * 1024 * 1024
# Asset uploads get their own body cap (MANIM_STUDIO_MAX_ASSET_BYTES plus multipart overhead) and a concurrency
# limit: the framework spools each upload to /tmp before the route runs, and the route copies it once more.
_UPLOAD_ROUTE = re.compile(r"^/api/projects/[^/]+/assets/?$")
_MULTIPART_OVERHEAD = 1024 * 1024
DEFAULT_MAX_CONCURRENT_UPLOADS = 3
_PUBLIC_ROUTES = frozenset({"/api/health", "/api/ready"})
_ROUTE_CLASSES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("login", re.compile(r"^/api/session/(login|redeem|signup)/?$")),
    ("render", re.compile(r"^/api/(renders|graphs/preview-frame|ai/proposal-runs/[^/]+/render)/?$")),
    ("ai", re.compile(r"^/api/(ai/(generate-graph|repair-graph|proposals|pipeline-runs|model|explain-node|suggest-animation|reindex"
                      r"|proposal-runs/[^/]+/repair-candidate)|renders/[^/]+/(vision-review|visual-repair)"
                      r"|projects/[^/]+/audio/tts)/?$")),
)
# Expensive read routes: probing decodes the whole uploaded audio file with FFmpeg on this host.
_READ_ROUTE_CLASSES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("render", re.compile(r"^/api/projects/[^/]+/assets/[^/]+/probe/?$")),
)

_LIMITED = {
    "login": "Too many sign-in attempts. Wait a minute, then try again.",
    "render": "Too many render or preview requests. Wait a minute, then try again.",
    "ai": "Too many AI requests. Wait a minute, then try again.",
}

_REDIS_FAILURE_BACKOFF_SECONDS = 15.0

_REDIS_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest[2] then
        retry_ms = math.min(window_ms, math.max(1, window_ms - (now_ms - tonumber(oldest[2]))))
    end
    return retry_ms
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 1000)
return 0
"""


@dataclass(frozen=True)
class RateLimit:
    requests: int
    window_seconds: float


def parse_rate_limits(value: str) -> dict[str, RateLimit]:
    """Parse `render=20/60,ai=10/60` into request counts per window in seconds."""
    limits: dict[str, RateLimit] = {}
    known = {name for name, _ in _ROUTE_CLASSES}
    for item in filter(None, (part.strip() for part in value.split(","))):
        match = re.fullmatch(r"([a-z]+)=(\d+)/(\d+(?:\.\d+)?)", item)
        if not match or match[1] not in known:
            raise ValueError(f"Invalid rate limit '{item}'. Use class=requests/seconds with classes {sorted(known)}.")
        requests, window = int(match[2]), float(match[3])
        if requests < 1 or not 0 < window <= 86_400:
            raise ValueError(f"Rate limit '{item}' needs at least one request and a window up to one day.")
        limits[match[1]] = RateLimit(requests, window)
    return limits


def route_class(method: str, path: str) -> str | None:
    if method == "POST":
        table = _ROUTE_CLASSES
    elif method in {"GET", "HEAD"}:
        table = _READ_ROUTE_CLASSES
    else:
        return None
    return next((name for name, pattern in table if pattern.match(path)), None)


class _SlidingWindow:
    """In-process limiter keyed by route class and client address, with optional Redis backend."""

    def __init__(
        self,
        limits: dict[str, RateLimit],
        clock: Callable[[], float] = time.monotonic,
        *,
        redis_url: str | None = None,
    ) -> None:
        self.limits = limits
        self.clock = clock
        self.lock = threading.Lock()
        self.events: dict[tuple[str, str], list[float]] = {}
        self._redis = None
        self._redis_script = None
        self._redis_backoff_until = 0.0
        self._redis_failure_backoff_seconds = _REDIS_FAILURE_BACKOFF_SECONDS
        # Since when shared limits were asked for but each process counts on its own.
        self._degraded_since: float | None = None
        if redis_url:
            try:
                import redis

                self._redis = redis.Redis.from_url(redis_url, socket_connect_timeout=1.0, socket_timeout=1.0)
                self._redis_script = self._redis.register_script(_REDIS_SLIDING_WINDOW_LUA)
            except Exception:
                _logger.warning("Could not initialize Redis rate limiter; falling back to in-process window")
                self._redis = None
                self._redis_failed()

    def _should_use_redis(self) -> bool:
        if self._redis_script is None:
            return False
        with self.lock:
            return self.clock() >= self._redis_backoff_until

    def _redis_failed(self) -> None:
        now = self.clock()
        with self.lock:
            self._redis_backoff_until = now + self._redis_failure_backoff_seconds
            if self._degraded_since is None:
                self._degraded_since = now
            degraded = now - self._degraded_since
        # One event for each failed attempt, so a monitor that reads only the latest log still sees how long it lasts.
        record("rate_limiter", backend="local", degraded_seconds=int(degraded))

    def _redis_answered(self) -> None:
        if self._degraded_since is None:
            return
        with self.lock:
            since, self._degraded_since = self._degraded_since, None
        if since is not None:
            record("rate_limiter", backend="redis", degraded_seconds=0, recovered_after_seconds=int(self.clock() - since))

    def status(self) -> tuple[str, float]:
        """The backend that counts requests now, and for how many seconds it has replaced Redis."""
        with self.lock:
            degraded = 0.0 if self._degraded_since is None else max(0.0, self.clock() - self._degraded_since)
            shared = self._redis_script is not None and self._degraded_since is None
        return "redis" if shared else "local", degraded

    def publish(self) -> None:
        """Set the limiter's gauges. Redis is asked first, so an outage or its end shows without any limited request."""
        if self._redis is not None and self._should_use_redis():
            try:
                self._redis.ping()
                self._redis_answered()
            except Exception:
                self._redis_failed()
        backend, degraded = self.status()
        access = "hosted" if hosted_mode() else "local"
        for name in ("redis", "local"):
            registry.rate_limiter_backend.set(name == backend, backend=name, access=access)
        registry.rate_limiter_degraded.set(degraded, access=access)

    def admit(self, name: str, client: str) -> float | None:
        """Record an admitted request, or return the seconds until one would be admitted."""
        limit = self.limits.get(name)
        if limit is None:
            return None
        if self._should_use_redis():
            try:
                window_ms = max(1, int(limit.window_seconds * 1000))
                member = uuid4().hex
                retry_ms = self._redis_script(
                    keys=[f"manim_studio:rl:{name}:{client}"],
                    args=[window_ms, limit.requests, member],
                )
                wait = max(0.001, float(retry_ms) / 1000.0) if int(retry_ms) > 0 else None
                self._redis_answered()
                return wait
            except Exception:
                self._redis_failed()
                _logger.warning(
                    "Redis rate limit check failed; falling back to in-process window for %.0fs",
                    self._redis_failure_backoff_seconds,
                )
        now = self.clock()
        with self.lock:
            recent = [moment for moment in self.events.get((name, client), ()) if now - moment < limit.window_seconds]
            if len(recent) >= limit.requests:
                self.events[(name, client)] = recent
                return max(0.001, limit.window_seconds - (now - recent[0]))
            recent.append(now)
            self.events[(name, client)] = recent
            if len(self.events) > 10_000:
                # Bound memory by forgetting clients whose windows have expired.
                self.events = {
                    key: moments
                    for key, moments in self.events.items()
                    if now - moments[-1] < self.limits[key[0]].window_seconds
                }
            return None

    async def admit_async(self, name: str, client: str) -> float | None:
        """Async admission wrapper offloading blocking Redis I/O to Starlette's worker threadpool."""
        if self._should_use_redis():
            return await run_in_threadpool(self.admit, name, client)
        return self.admit(name, client)


class _BodyTooLarge(Exception):
    pass


class HostedControls:
    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str | None = None,
        max_request_bytes: int | None = None,
        rate_limits: dict[str, RateLimit] | None = None,
        clock: Callable[[], float] = time.monotonic,
        max_upload_bytes: int | None = None,
        max_concurrent_uploads: int | None = None,
    ) -> None:
        settings = get_settings()
        self.app = app
        self.token = (token if token is not None else settings.hosted.api_token).strip() or None
        configured_bytes = os.environ.get("MANIM_STUDIO_MAX_REQUEST_BYTES", "").strip()
        self.max_request_bytes = max_request_bytes if max_request_bytes is not None else (
            int(configured_bytes) if configured_bytes else DEFAULT_MAX_REQUEST_BYTES
        )
        if self.max_request_bytes < 1024:
            raise ValueError("MANIM_STUDIO_MAX_REQUEST_BYTES must be at least 1024.")
        limits = rate_limits if rate_limits is not None else parse_rate_limits(settings.hosted.rate_limits_raw)
        if hosted_mode() and "login" not in limits:
            limits = {**limits, "login": RateLimit(12, 60)}
        use_redis = (
            rate_limits is None
            and clock is time.monotonic
            and settings.hosted.redis_rate_limits
            and bool(settings.render.redis_url)
        )
        self.limiter = _SlidingWindow(limits, clock, redis_url=settings.render.redis_url if use_redis else None)
        if max_upload_bytes is None:
            asset_bytes = parse_positive_int_env("MANIM_STUDIO_MAX_ASSET_BYTES", 100 * 1024 * 1024)
            self.max_upload_bytes = asset_bytes + _MULTIPART_OVERHEAD
        else:
            if max_upload_bytes < 1:
                raise ValueError("max_upload_bytes must be at least 1.")
            self.max_upload_bytes = max_upload_bytes
        configured_uploads = os.environ.get("MANIM_STUDIO_MAX_CONCURRENT_UPLOADS", "").strip()
        self.max_concurrent_uploads = max_concurrent_uploads if max_concurrent_uploads is not None else int(
            configured_uploads or DEFAULT_MAX_CONCURRENT_UPLOADS
        )
        if self.max_concurrent_uploads < 1:
            raise ValueError("MANIM_STUDIO_MAX_CONCURRENT_UPLOADS must be at least 1.")
        self.uploads_in_flight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, method = scope.get("path", ""), scope.get("method", "GET")
        if path == "/metrics":
            await run_in_threadpool(self.limiter.publish)
        if not path.startswith("/api/") or method == "OPTIONS":
            await self.app(scope, receive, send)
            return
        if self.token and not hosted_mode() and path not in _PUBLIC_ROUTES and not self._authorized(scope):
            record("admission_rejected", reason="unauthenticated")
            await _reply(send, 401, "Authentication is required.", {"www-authenticate": "Bearer"})
            return
        if name := route_class(method, path):
            client = (scope.get("client") or ("unknown", 0))[0]
            if (retry_after := await self.limiter.admit_async(name, client)) is not None:
                record("admission_rejected", reason="rate_limited", route_class=name)
                await _reply(
                    send,
                    429,
                    _LIMITED.get(name, "Too many requests. Wait a minute, then try again."),
                    {"retry-after": str(math.ceil(retry_after))},
                )
                return
        upload = method == "POST" and bool(_UPLOAD_ROUTE.match(path))
        limit = self.max_upload_bytes if upload else self.max_request_bytes
        too_large_detail = (
            f"The file is larger than the {max(1, (limit - _MULTIPART_OVERHEAD) // (1024 * 1024))} MB upload limit."
            if upload
            else "The request body is too large."
        )
        declared = _content_length(scope)
        if declared is not None and declared > limit:
            record("admission_rejected", reason="request_too_large")
            await _reply(send, 413, too_large_detail)
            return
        if upload:
            # No await between this check and the increment, so concurrent requests on the event loop cannot overshoot.
            if self.uploads_in_flight >= self.max_concurrent_uploads:
                record("admission_rejected", reason="uploads_busy")
                await _reply(send, 429, "Several uploads are already in progress. Try again in a minute.", {"retry-after": "30"})
                return
            self.uploads_in_flight += 1
        try:
            await self._bounded(scope, receive, send, limit, too_large_detail)
        finally:
            if upload:
                self.uploads_in_flight -= 1

    async def _bounded(self, scope: Scope, receive: Receive, send: Send, limit: int, too_large_detail: str) -> None:
        received = 0
        started = too_large = False

        async def bounded_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    too_large = True
                    raise _BodyTooLarge
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started
            if too_large:
                # The framework may convert the interrupted read into its own
                # parsing error. Replace that response with the size rejection.
                if message["type"] == "http.response.start" and not started:
                    started = True
                    await _reply(send, 413, too_large_detail)
                return
            if message["type"] == "http.response.start":
                started = True
                message = {**message, "headers": apply_security_headers(message.get("headers", ()))}
            await send(message)

        try:
            await self.app(scope, bounded_receive, tracked_send)
        except _BodyTooLarge:
            pass
        if too_large:
            record("admission_rejected", reason="request_too_large")
            if not started:
                await _reply(send, 413, too_large_detail)

    def _authorized(self, scope: Scope) -> bool:
        for name, value in scope.get("headers", ()):
            if name == b"authorization":
                scheme, _, credential = value.decode("latin-1").partition(" ")
                return scheme.casefold() == "bearer" and hmac.compare_digest(
                    credential.strip().encode(), self.token.encode()
                )
        return False


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", ()):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _reply(send: Send, status: int, detail: str, headers: dict[str, str] | None = None) -> None:
    body = json.dumps({"detail": detail}).encode()
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    raw.extend((key.encode(), value.encode()) for key, value in (headers or {}).items())
    raw = apply_security_headers(raw)
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": body})
