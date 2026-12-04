from __future__ import annotations

import json
from unittest import TestCase

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.hosted_controls import HostedControls, RateLimit, parse_rate_limits, route_class
from app.main import app as studio_app
from app.telemetry import logger


def fixture_app() -> FastAPI:
    application = FastAPI()

    @application.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.post("/api/graphs/validate")
    async def validate(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    @application.post("/api/renders")
    def render() -> dict[str, str]:
        return {"status": "queued"}

    @application.post("/api/ai/proposals")
    def proposal() -> dict[str, str]:
        return {"status": "ready"}

    @application.post("/api/projects/{project_id}/assets")
    async def upload(project_id: str, request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    return application


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_rate_limit_configuration_is_validated() -> None:
    assert parse_rate_limits("render=20/60, ai=5/30.5") == {"render": RateLimit(20, 60), "ai": RateLimit(5, 30.5)}
    assert parse_rate_limits("") == {}
    for invalid in ("render=0/60", "unknown=1/60", "render=1/0", "render=1/100000", "render:1/60"):
        with pytest.raises(ValueError):
            parse_rate_limits(invalid)


def test_expensive_routes_are_classified_and_reads_are_not() -> None:
    assert route_class("POST", "/api/renders") == "render"
    assert route_class("POST", "/api/graphs/preview-frame") == "render"
    assert route_class("POST", "/api/ai/proposal-runs/run-1/render") == "render"
    assert route_class("POST", "/api/ai/generate-graph") == "ai"
    assert route_class("POST", "/api/renders/job-1/vision-review") == "ai"
    assert route_class("POST", "/api/renders/job-1/visual-repair") == "ai"
    assert route_class("GET", "/api/renders/job-1") is None
    assert route_class("POST", "/api/renders/job-1/cancel") is None
    assert route_class("POST", "/api/graphs/validate") is None


def test_rate_limits_are_per_class_and_client_and_reopen_after_the_window() -> None:
    clock = Clock()
    controls = HostedControls(fixture_app(), rate_limits={"render": RateLimit(2, 60)}, clock=clock)
    client = TestClient(controls)
    assert [client.post("/api/renders").status_code for _ in range(2)] == [200, 200]
    limited = client.post("/api/renders")
    assert limited.status_code == 429
    assert limited.json() == {"detail": "Too many render or preview requests. Wait a minute, then try again."}
    assert limited.headers["retry-after"] == "60"
    # Other classes, cheap routes, and other clients keep working.
    assert client.post("/api/ai/proposals").status_code == 200
    assert client.post("/api/graphs/validate", content=b"{}").status_code == 200
    other = TestClient(controls, client=("198.51.100.7", 50000))
    assert other.post("/api/renders").status_code == 200
    clock.now += 59.5
    assert client.post("/api/renders").headers["retry-after"] == "1"
    clock.now += 0.5
    assert client.post("/api/renders").status_code == 200


def test_people_behind_the_hosted_proxy_get_their_own_rate_limits(monkeypatch) -> None:
    from uvicorn.config import Config
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    def behind_nginx() -> TestClient:
        controls = HostedControls(fixture_app(), rate_limits={"render": RateLimit(1, 60)}, clock=Clock())
        proxied = ProxyHeadersMiddleware(controls, trusted_hosts=Config(controls).forwarded_allow_ips)
        return TestClient(proxied, client=("172.30.0.5", 40000))  # Every request arrives from the nginx container.

    def first_try(client: TestClient, person: str) -> int:
        return client.post("/api/renders", headers={"X-Forwarded-For": person}).status_code

    # uvicorn's default trusts only 127.0.0.1, so everyone shared one bucket behind nginx.
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    shared = behind_nginx()
    assert [first_try(shared, "203.0.113.1"), first_try(shared, "203.0.113.2")] == [200, 429]
    # docker-compose.hosted.yml trusts the proxy; nginx overwrites X-Forwarded-For with the real address.
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    separate = behind_nginx()
    assert [first_try(separate, "203.0.113.1"), first_try(separate, "203.0.113.2")] == [200, 200]
    assert first_try(separate, "203.0.113.1") == 429


def test_shared_token_gate_uses_bearer_credentials_and_keeps_health_public() -> None:
    client = TestClient(HostedControls(fixture_app(), token="correct-horse"))
    assert client.get("/api/health").status_code == 200
    missing = client.post("/api/graphs/validate", content=b"{}")
    assert (missing.status_code, missing.headers["www-authenticate"]) == (401, "Bearer")
    for header in ("Bearer wrong", "Basic correct-horse", "Bearer", "correct-horse"):
        assert client.post("/api/graphs/validate", content=b"{}",
                           headers={"Authorization": header}).status_code == 401, header
    accepted = client.post("/api/graphs/validate", content=b"{}", headers={"Authorization": "Bearer correct-horse"})
    assert accepted.json() == {"bytes": 2}
    # CORS preflight carries no credentials and is answered by the CORS layer.
    assert client.options("/api/graphs/validate").status_code != 401


def test_oversized_bodies_are_rejected_before_handlers_including_chunked_uploads() -> None:
    client = TestClient(HostedControls(fixture_app(), max_request_bytes=2048))
    assert client.post("/api/graphs/validate", content=b"x" * 2048).json() == {"bytes": 2048}
    declared = client.post("/api/graphs/validate", content=b"x" * 2049)
    assert (declared.status_code, declared.json()) == (413, {"detail": "The request body is too large."})

    def chunks():
        for _ in range(4):
            yield b"y" * 1024

    streamed = client.post("/api/graphs/validate", content=chunks())
    assert streamed.status_code == 413
    # Asset uploads stream to storage and enforce their own configurable limit.
    assert client.post("/api/projects/p/assets", content=b"z" * 8192).json() == {"bytes": 8192}


def test_uploads_have_their_own_size_cap_and_a_concurrency_limit() -> None:
    controls = HostedControls(fixture_app(), max_request_bytes=2048, max_upload_bytes=1024 * 1024 + 8192,
                              max_concurrent_uploads=2)
    client = TestClient(controls)
    assert client.post("/api/projects/p/assets", content=b"z" * 8192).json() == {"bytes": 8192}
    too_big = client.post("/api/projects/p/assets", content=b"z" * (1024 * 1024 + 8193))
    assert too_big.status_code == 413 and "upload limit" in too_big.json()["detail"]

    def chunks():
        for _ in range(1100):
            yield b"y" * 1024

    assert client.post("/api/projects/p/assets", content=chunks()).status_code == 413  # Chunked, no Content-Length.
    assert controls.uploads_in_flight == 0
    controls.uploads_in_flight = 2  # Two uploads still streaming.
    busy = client.post("/api/projects/p/assets", content=b"z")
    assert (busy.status_code, busy.headers["retry-after"]) == (429, "30")
    assert client.get("/api/projects/p/assets").status_code != 429  # Listing assets is not an upload.
    controls.uploads_in_flight = 1
    assert client.post("/api/projects/p/assets", content=b"z").status_code == 200
    assert controls.uploads_in_flight == 1


def test_the_studio_api_applies_the_size_cap_with_telemetry_and_cors() -> None:
    client = TestClient(studio_app)
    with TestCase().assertLogs(logger, level="INFO") as captured:
        response = client.post("/api/graphs/validate", content=b"{" + b" " * (8 * 1024 * 1024) + b"}",
                               headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:5173"})
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert len(response.headers["x-request-id"]) == 32
    records = [json.loads(record.getMessage()) for record in captured.records]
    assert {"event": "admission_rejected", "reason": "request_too_large",
            "request_id": response.headers["x-request-id"]} in records
    assert client.post("/api/graphs/validate", json={"graph": {"nodes": [], "edges": []}}).status_code == 200
