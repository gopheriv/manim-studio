"""Tests for production modernization: typed settings, error taxonomy, observability, pooling, and lifecycle."""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db, http_client
from app.celery_app import celery_app
from app.config import get_settings, reset_settings_cache, validate_startup_config
from app.container import LazyThreadPoolExecutor
from app.errors import ConflictError, NotFoundError, QuotaExceededError, register_exception_handlers
from app.hosted_controls import _REDIS_SLIDING_WINDOW_LUA, RateLimit, _SlidingWindow
from app.main import app as studio_app
from app.models import RenderJobRecord
from app.observability.logging import JsonLogFormatter, bind_request_id
from app.observability.metrics import registry, render_prometheus
from app.observability.middleware import RequestTelemetry
from app.remote_rendering import RemoteRenderRunner
from app.render_identity import ArtifactManifest, RenderEnvironment, RenderIdentity, VideoVerification
from app.render_tasks import _busy_retry_countdown
from app.rendering import RenderManager, _ActiveJob
from app.retrieval.knowledge import KnowledgeIndex, KnowledgeRecord
from app.routers import system


def test_typed_settings_react_to_env_changes_and_validate_log_format(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_settings_cache()
    monkeypatch.setenv("MANIM_STUDIO_CORS_ORIGINS", "https://a.example.com/, https://b.example.com ")
    monkeypatch.setenv("MANIM_STUDIO_DB_POOL_SIZE", "16")
    monkeypatch.setenv("MANIM_STUDIO_LOG_FORMAT", "json")
    monkeypatch.setenv("MANIM_STUDIO_CELERY_MAX_TASKS_PER_CHILD", "40")

    settings = validate_startup_config()
    assert settings.cors_origins == ("https://a.example.com", "https://b.example.com")
    assert settings.database.pool_size == 16
    assert settings.telemetry.log_format == "json"
    assert settings.render.celery_max_tasks_per_child == 40
    # Cached hit returns exact same instance when env has not changed.
    assert get_settings() is settings

    monkeypatch.setenv("MANIM_STUDIO_LOG_FORMAT", "xml")
    with pytest.raises(ValueError, match="MANIM_STUDIO_LOG_FORMAT"):
        validate_startup_config()


def test_domain_errors_and_unhandled_500_handler_return_safe_json_with_headers() -> None:
    mini = FastAPI()
    register_exception_handlers(mini)
    mini.add_middleware(RequestTelemetry)

    @mini.get("/api/not-found")
    def missing() -> None:
        raise NotFoundError("Item missing.")

    @mini.get("/api/quota")
    def quota() -> None:
        raise QuotaExceededError("Slow down.", headers={"Retry-After": "15"})

    @mini.get("/api/conflict")
    def conflict() -> None:
        raise ConflictError("Already exists.")

    @mini.get("/api/boom")
    def boom() -> None:
        raise RuntimeError("sensitive internal traceback detail")

    client = TestClient(mini, raise_server_exceptions=False)
    r404 = client.get("/api/not-found")
    assert r404.status_code == 404
    assert r404.json() == {"detail": "Item missing."}
    assert r404.headers["x-content-type-options"] == "nosniff"
    assert r404.headers["referrer-policy"] == "no-referrer"
    assert r404.headers["x-frame-options"] == "DENY"
    assert "permissions-policy" in r404.headers

    r429 = client.get("/api/quota")
    assert r429.status_code == 429
    assert r429.headers["retry-after"] == "15"

    r409 = client.get("/api/conflict")
    assert r409.status_code == 409

    captured_json_logs: list[dict[str, object]] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured_json_logs.append(json.loads(JsonLogFormatter().format(record)))

    error_logger = logging.getLogger("app.errors")
    handler = _CaptureHandler()
    error_logger.addHandler(handler)
    try:
        r500 = client.get("/api/boom")
    finally:
        error_logger.removeHandler(handler)

    assert r500.status_code == 500
    assert r500.json() == {"detail": "Internal server error."}
    assert "sensitive internal traceback" not in r500.text
    assert r500.headers["x-content-type-options"] == "nosniff"
    req_id = r500.headers.get("x-request-id")
    assert req_id and len(req_id) == 32
    assert any(entry.get("request_id") == req_id and "Unhandled application error" in str(entry.get("message")) for entry in captured_json_logs)


def test_prometheus_metrics_endpoint_exposes_valid_text_format(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    registry.reset()
    client = TestClient(studio_app)
    assert client.get("/api/ready").status_code == 200
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert "no-store" in resp.headers["cache-control"]
    body = resp.text
    assert "# TYPE manim_studio_http_requests_total counter" in body
    assert 'route="/api/ready"' in body
    assert "# TYPE manim_studio_http_request_duration_seconds histogram" in body
    assert "# TYPE manim_studio_renders_active gauge" in body
    assert "manim_studio_renders_active" in render_prometheus(active_renders=2)


def test_json_log_formatter_includes_request_id() -> None:
    formatter = JsonLogFormatter()
    with bind_request_id("0123456789abcdef0123456789abcdef"):
        rec = logging.LogRecord("app.test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        parsed = json.loads(formatter.format(rec))
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "app.test"
    assert parsed["message"] == "hello world"
    assert parsed["request_id"] == "0123456789abcdef0123456789abcdef"


def test_readiness_checks_redis_broker_in_celery_mode(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("MANIM_STUDIO_RENDER_QUEUE", "celery")
    client = TestClient(studio_app)

    monkeypatch.setattr(system, "_check_broker", lambda: False)
    degraded = client.get("/api/ready")
    assert degraded.status_code == 503
    assert degraded.json() == {"status": "degraded", "databaseReady": True, "brokerReady": False}

    monkeypatch.setattr(system, "_check_broker", lambda: True)
    ready = client.get("/api/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "databaseReady": True, "brokerReady": True}


def test_knowledge_index_lazy_and_thread_safe_reload() -> None:
    idx = KnowledgeIndex(lazy=True)
    assert idx._snapshot is None
    sample = KnowledgeRecord(
        id="test:1",
        kind="component",
        title="Circle",
        text="Draw a circle",
        component_ids=("geometry.circle",),
        tags=("circle",),
        source_title="Test",
        source_url="repo://test",
        source_version="1.0.0",
        retrieved_at=None,
        supported_manim_versions=(),
    )
    eager = KnowledgeIndex([sample])
    assert len(eager.records) == 1
    with patch("app.retrieval.knowledge._IndexSnapshot.build", return_value=eager._snapshot):
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(idx.reload) for _ in range(8)]
            assert all(f.result(timeout=5) == 1 for f in futs)


def test_lazy_executor_and_engine_lifecycle() -> None:
    executor = LazyThreadPoolExecutor(lambda: 1, thread_name_prefix="test-lazy")
    assert executor._executor is None
    assert executor.submit(lambda x: x + 1, 41).result(timeout=5) == 42
    executor.shutdown(wait=True)
    with pytest.raises(RuntimeError):
        executor.submit(lambda: 1)
    executor.reopen()
    assert executor.submit(lambda: 99).result(timeout=5) == 99
    executor.shutdown(wait=True)

    # Disposing engines clears cache cleanly.
    db.dispose_engines()
    assert not db._engines


def test_celery_resilience_and_backoff_bounds() -> None:
    assert celery_app.conf.task_soft_time_limit is not None
    assert celery_app.conf.task_time_limit > celery_app.conf.task_soft_time_limit
    assert celery_app.conf.worker_max_tasks_per_child >= 1
    for retries in (0, 1, 5, 20):
        delay = _busy_retry_countdown(retries)
        assert 5.0 <= delay <= 62.0


def test_http_client_propagates_request_id_and_enforces_size_limit() -> None:
    seen_headers: dict[str, str] = {}

    class _FakeResp:
        status = 200
        headers: dict[str, str] = {}

        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self, n: int = -1) -> bytes:
            return self._data[:n] if n >= 0 else self._data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=10):
        seen_headers.update(dict(req.header_items()))
        return _FakeResp(b'{"ok":true}')

    with bind_request_id("fedcba9876543210fedcba9876543210"):
        data = http_client.request_json(
            "GET",
            "https://example.test/ping",
            propagate_request_id=True,
            urlopen_override=fake_urlopen,
        )
    assert data == {"ok": True}
    assert seen_headers.get("X-request-id") == "fedcba9876543210fedcba9876543210"

    with pytest.raises(http_client.HTTPTransportError, match="exceeded"):
        http_client.request_bytes(
            "GET",
            "https://example.test/huge",
            max_bytes=4,
            urlopen_override=lambda req, timeout=10: _FakeResp(b"0123456789"),
        )


def test_http_client_real_loopback_redirects_status_and_oversized_socket_cleanup() -> None:
    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            if self.path == "/redir":
                self.send_response(302)
                self.send_header("Location", "/target")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path == "/target":
                body = b'{"redirected":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/huge":
                body = b"A" * (256 * 1024)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass
            elif self.path == "/ok":
                body = b'{"healthy":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    http_client.close_pools()
    try:
        base = f"http://127.0.0.1:{port}"
        # allow_redirects=True follows 302 and parses destination JSON
        resp = http_client.request_bytes("GET", f"{base}/redir", allow_redirects=True)
        assert resp.status == 200
        assert json.loads(resp.body) == {"redirected": True}
        assert http_client.request_json("GET", f"{base}/redir", allow_redirects=True) == {"redirected": True}

        # allow_redirects=False raises HTTPStatusError(302) instead of returning empty 302 body
        with pytest.raises(http_client.HTTPStatusError) as exc_info:
            http_client.request_bytes("GET", f"{base}/redir", allow_redirects=False)
        assert exc_info.value.status == 302

        # Aborting oversized stream closes the unread socket so the next pooled request is never corrupted
        with pytest.raises(http_client.HTTPTransportError, match="exceeded"):
            http_client.request_bytes("GET", f"{base}/huge", max_bytes=1024, allow_redirects=True)
        assert http_client.request_json("GET", f"{base}/ok", allow_redirects=True) == {"healthy": True}
    finally:
        http_client.close_pools()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_render_manager_shutdown_detaches_without_user_cancelling(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.engine_for_url()

    # 1. Local mode: shutdown stops child process and leaves DB status="running" (not "cancelled"/"failed")
    local_mgr = RenderManager(queue_mode="local")
    local_job_id = str(uuid4())
    local_dir = local_mgr._job_dir(local_job_id)
    local_dir.mkdir(parents=True)
    (local_dir / "scene.py").write_text("from manim import Scene\nclass Main(Scene):\n    def construct(self): pass\n", encoding="utf-8")
    (local_dir / "render.log").write_text("Queued.\n", encoding="utf-8")
    now = datetime.now(UTC)
    with db.session_scope() as session:
        session.add(
            RenderJobRecord(
                id=local_job_id,
                status="queued",
                quality="preview",
                created_at=now,
                updated_at=now,
                request_data={"renderProfile": {"quality": "preview"}},
                cancel_requested=False,
                logs_path=str(local_dir / "render.log"),
            )
        )

    started_evt = threading.Event()
    active_local = _ActiveJob()
    local_mgr.active[local_job_id] = active_local
    real_popen = subprocess.Popen

    def fake_popen(cmd, **kwargs):
        started_evt.set()
        # Mimic render_supervisor.py: block on stdin EOF and exit with non-zero code on shutdown
        return real_popen(
            [sys.executable, "-c", "import sys; sys.stdin.read(); sys.exit(15)"],
            **{k: v for k, v in kwargs.items() if k != "cwd"},
        )

    with patch("app.rendering.subprocess.Popen", side_effect=fake_popen):
        worker = threading.Thread(target=local_mgr._run, args=(local_job_id, "preview", active_local))
        worker.start()
        assert started_evt.wait(timeout=5)
        # Wait briefly for active.process assignment
        while active_local.process is None and worker.is_alive():
            threading.Event().wait(0.02)
        local_mgr.shutdown(wait=False)
        worker.join(timeout=10)

    assert not worker.is_alive()
    assert active_local.stopping.is_set()
    assert not active_local.cancelled.is_set()
    local_after = local_mgr.get(local_job_id)
    assert local_after is not None
    assert local_after.status == "running"

    # 2. Remote mode: shutdown detaches _follow() cleanly without cancelling the remote job
    remote_mgr = RenderManager(queue_mode="remote")
    remote_job_id = str(uuid4())
    remote_dir = remote_mgr._job_dir(remote_job_id)
    remote_dir.mkdir(parents=True)
    (remote_dir / "render.log").write_text("Queued.\n", encoding="utf-8")
    with db.session_scope() as session:
        session.add(
            RenderJobRecord(
                id=remote_job_id,
                status="running",
                quality="preview",
                created_at=now,
                updated_at=now,
                request_data={"remoteJobId": "rem-123"},
                cancel_requested=False,
                logs_path=str(remote_dir / "render.log"),
            )
        )

    polled = threading.Event()
    cancel_calls: list[str] = []

    class _FakeClient:
        name = "test-renderer"

        def job(self, rid: str) -> dict[str, object]:
            polled.set()
            return {"status": "running", "stage": "running", "message": "Rendering"}

        def cancel(self, rid: str) -> None:
            cancel_calls.append(rid)

    active_remote = _ActiveJob()
    remote_mgr.active[remote_job_id] = active_remote
    runner = RemoteRenderRunner(remote_mgr, client_factory=_FakeClient)
    follow_thread = threading.Thread(target=runner.run, args=(remote_job_id, active_remote))
    follow_thread.start()
    assert polled.wait(timeout=5)
    remote_mgr.shutdown(wait=False)
    follow_thread.join(timeout=5)

    assert not follow_thread.is_alive()
    assert cancel_calls == []
    with db.session_scope() as session:
        rec = session.get(RenderJobRecord, remote_job_id)
        assert rec is not None
        assert rec.status == "running"
        assert not rec.cancel_requested
        assert not (rec.request_data or {}).get("remoteCancelPending")


def test_redis_rate_limiter_lua_clock_unique_member_non_blocking_and_backoff() -> None:
    # Verify Lua script uses Redis server TIME and clamps retry_ms within [1, window_ms].
    assert "redis.call('TIME')" in _REDIS_SLIDING_WINDOW_LUA
    assert "math.min(window_ms" in _REDIS_SLIDING_WINDOW_LUA

    seen_calls: list[tuple[list[str], list[object], int]] = []
    main_thread_id = threading.get_ident()

    def fake_script(*, keys: list[str], args: list[object]) -> int:
        seen_calls.append((keys, args, threading.get_ident()))
        return 0

    now = [100.0]
    limiter = _SlidingWindow({"ai": RateLimit(2, 60.0)}, clock=lambda: now[0])
    limiter._redis_script = fake_script

    async def run_calls() -> None:
        assert await limiter.admit_async("ai", "127.0.0.1") is None
        assert await limiter.admit_async("ai", "127.0.0.1") is None

    asyncio.run(run_calls())
    assert len(seen_calls) == 2
    # Offloaded to worker thread (not event loop thread), with unique 32-char hex members and 3 args (no client clock)
    assert all(tid != main_thread_id for _, _, tid in seen_calls)
    assert all(len(args) == 3 for _, args, _ in seen_calls)
    assert seen_calls[0][1][2] != seen_calls[1][1][2]

    # Failure activates backoff so subsequent calls skip Redis and fall back immediately to in-process window
    fail_count = 0

    def failing_script(*, keys: list[str], args: list[object]) -> int:
        nonlocal fail_count
        fail_count += 1
        raise ConnectionError("redis unreachable")

    limiter._redis_script = failing_script
    limiter._redis_failure_backoff_seconds = 10.0

    async def run_outage() -> list[float | None]:
        r1 = await limiter.admit_async("ai", "10.0.0.2")
        r2 = await limiter.admit_async("ai", "10.0.0.2")
        r3 = await limiter.admit_async("ai", "10.0.0.2")
        return [r1, r2, r3]

    r1, r2, r3 = asyncio.run(run_outage())
    assert fail_count == 1  # Redis probed only once during backoff window
    assert r1 is None and r2 is None
    assert r3 is not None and r3 > 0  # In-process fallback enforced limit=2


def test_a_limiter_that_loses_redis_says_so_until_redis_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    now, up = [100.0], [True]

    def answer(**_kwargs) -> int:
        if not up[0]:
            raise ConnectionError("redis unreachable")
        return 0

    limiter = _SlidingWindow({"ai": RateLimit(2, 60.0)}, clock=lambda: now[0])
    assert limiter.status() == ("local", 0.0)  # Nothing else was asked for, so this is no outage.
    limiter._redis_script, limiter._redis = answer, SimpleNamespace(ping=answer)
    assert limiter.status() == ("redis", 0.0)
    up[0] = False
    limiter.admit("ai", "10.0.0.1")
    now[0] += 40
    limiter.admit("ai", "10.0.0.1")  # Redis is asked again and fails again: the outage goes on.
    monkeypatch.setattr("app.hosted_controls.hosted_mode", lambda: True)
    limiter.publish()
    assert limiter.status() == ("local", 40.0)
    text = render_prometheus(queue_age=12.5)
    assert 'manim_studio_rate_limiter_backend{backend="local",access="hosted"} 1' in text
    assert 'manim_studio_rate_limiter_backend{backend="redis",access="hosted"} 0' in text
    assert 'manim_studio_rate_limiter_degraded_seconds{access="hosted"} 40' in text
    assert "manim_studio_render_queue_oldest_seconds 12.5" in text
    # Redis comes back while nobody sends a limited request: reading the metrics finds out.
    up[0] = True
    now[0] += 20
    limiter.publish()
    assert limiter.status() == ("redis", 0.0)
    assert 'manim_studio_rate_limiter_degraded_seconds{access="hosted"} 0' in render_prometheus()
    assert "manim_studio_render_queue_oldest_seconds NaN" in render_prometheus()


def test_metrics_show_the_age_of_the_oldest_queued_render(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.engine_for_url()
    client = TestClient(studio_app)
    assert "manim_studio_render_queue_oldest_seconds 0\n" in client.get("/metrics").text
    with db.session_scope() as session:
        for status, minutes in (("queued", 3), ("queued", 1), ("running", 60)):
            since = datetime.now(UTC) - timedelta(minutes=minutes)
            session.add(RenderJobRecord(id=str(uuid4()), status=status, quality="preview", request_data={}, logs_path="render.log",
                                        created_at=since, updated_at=since))
    line = next(line for line in client.get("/metrics").text.splitlines() if line.startswith("manim_studio_render_queue_oldest_seconds"))
    assert 180 <= float(line.split()[1]) < 200


def test_render_manager_publish_output_routes_through_set_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.engine_for_url()

    manager = RenderManager(queue_mode="local")
    job_id = str(uuid4())
    job_dir = manager._job_dir(job_id)
    job_dir.mkdir(parents=True)
    output_path = job_dir / "output.mp4"
    output_bytes = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2048
    output_path.write_bytes(output_bytes)
    now = datetime.now(UTC)
    with db.session_scope() as session:
        session.add(
            RenderJobRecord(
                id=job_id,
                status="running",
                quality="preview",
                created_at=now,
                updated_at=now,
                request_data={"renderProfile": {"quality": "preview"}, "renderStage": "verifying", "renderAttempts": 1},
                cancel_requested=False,
                logs_path=str(job_dir / "render.log"),
            )
        )

    manifest = ArtifactManifest(
        jobId=job_id,
        identity=RenderIdentity(
            sourceHash="a" * 64,
            compilerVersion="test-compiler",
            renderProfile={"quality": "preview"},
            environment=RenderEnvironment(
                fingerprint="c" * 64,
                engineVersion="0.21.0",
                dependencies={"python": "3.13", "manim": "0.21.0"},
                resources={},
                cacheable=True,
                findings=[],
            ),
        ),
        startedAt=now,
        completedAt=now,
        artifact=str(output_path),
        verification=VideoVerification(
            sha256="b" * 64,
            sizeBytes=len(output_bytes),
            codec="h264",
            width=320,
            height=180,
            frameRate="12/1",
            duration=0.5,
            decoded=True,
        ),
        environmentStable=True,
    )

    observed: list[tuple[str, bool]] = []
    real_set_status = manager._set_status

    def spy_set_status(*args, **kwargs):
        job = real_set_status(*args, **kwargs)
        if job is not None:
            observed.append((job.stage, job.has_manifest))
        return job

    with patch.object(manager, "_set_status", side_effect=spy_set_status):
        completed = manager._publish_output(job_id, output_path, manifest)

    assert completed is not None
    assert completed.status == "succeeded"
    assert completed.stage == "completed"
    assert completed.has_manifest is True
    assert observed == [("completed", True)]
