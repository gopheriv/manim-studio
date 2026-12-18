"""Independent Gate 2 regression tests for production-hardening edge cases."""
from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import api_support
from app.main import app
from app.rendering import RenderManager


@pytest.mark.parametrize("empty_value", ["", "   "])
def test_upload_project_asset_treats_whitespace_empty_max_asset_bytes_as_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path, empty_value: str
) -> None:
    """Startup validation and HostedControls treat empty MANIM_STUDIO_MAX_ASSET_BYTES as default; upload must match."""
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("MANIM_STUDIO_MAX_ASSET_BYTES", empty_value)

    manager = RenderManager(queue_mode="local")
    try:
        with patch.object(api_support, "render_manager", manager), TestClient(app) as client:
            created = client.post("/api/projects", json={"id": str(uuid4()), "name": "Empty Env Upload"})
            assert created.status_code == 201, created.text
            project_id = created.json()["id"]

            upload = client.post(
                f"/api/projects/{project_id}/assets",
                files={"file": ("hello.txt", b"hello", "text/plain")},
            )
            assert upload.status_code == 201, upload.text
            assert upload.json()["sizeBytes"] == 5
    finally:
        manager.executor.shutdown(wait=True, cancel_futures=True)
