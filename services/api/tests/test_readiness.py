"""Readiness turns a degraded database into a 503 that health checks and monitors act on."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.main import app
from app.routers import system


@pytest.fixture(params=["local", "hosted"])
def client(request, monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if request.param == "hosted":
        monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
        monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test")
    with TestClient(app, base_url="https://studio.example.test") as test_client:
        yield test_client


def test_ready_without_signing_in_while_the_database_answers(client):
    response = client.get("/api/ready")
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ready", "databaseReady": True}
    assert "no-store" in response.headers["cache-control"]


def test_not_ready_while_the_database_is_down_but_health_still_explains(client, monkeypatch):
    def unreachable():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(system, "database_is_ready", unreachable)
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "databaseReady": False}
    health = client.get("/api/health")
    assert health.status_code == 200 and health.json()["status"] == "degraded"
