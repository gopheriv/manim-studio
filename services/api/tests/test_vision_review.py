from __future__ import annotations

import base64
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from uuid import uuid4

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.db import session_scope
from app.main import app
from app.models import RenderJobRecord
from app.render_identity import ArtifactManifest
from app.visual.contract import FrameSample, VisualFinding, VisualReport
from app.visual.vision_review import select_frames, vision_output_schema


def test_vision_region_is_nullable_and_required_for_strict_provider_output():
    issue = vision_output_schema()["$defs"]["VisionIssue"]
    assert set(issue["required"]) == set(issue["properties"])
    region = issue["properties"]["region"]
    assert "default" not in region and {"type": "null"} in region["anyOf"]


@pytest.fixture
def export(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_VISION_PROVIDER", "openai")
    monkeypatch.setenv("MANIM_STUDIO_VISION_MODEL", "fixture-model")
    monkeypatch.setenv("MANIM_STUDIO_OPENAI_BASE_URL", "https://vision.example.test/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    path = tmp_path / "video.mp4"
    with av.open(str(path), mode="w") as video:
        stream = video.add_stream("mpeg4", rate=4)
        stream.width, stream.height, stream.pix_fmt = 32, 24, "yuv420p"
        for index in range(4):
            frame = av.VideoFrame.from_ndarray(np.full((24, 32, 3), 50 + index * 40, dtype=np.uint8), format="rgb24")
            video.mux(stream.encode(frame))
        video.mux(stream.encode())
    artifact = path.read_bytes()
    now = datetime.now(UTC)
    manifest = ArtifactManifest.model_validate({
        "jobId": str(uuid4()), "artifact": str(path), "startedAt": now, "completedAt": now,
        "environmentStable": True, "identity": {
            "irDigest": "fixture-ir", "sourceHash": "fixture-source", "compilerVersion": "fixture", "renderProfile": {},
            "environment": {"fingerprint": "fixture", "engineVersion": "fixture", "dependencies": {}, "resources": {},
                            "cacheable": True, "findings": []},
        }, "verification": {"sha256": hashlib.sha256(artifact).hexdigest(), "sizeBytes": len(artifact),
                            "codec": "mpeg4", "width": 32, "height": 24, "frameRate": "4/1", "duration": 1},
        "visualReport": {"status": "complete", "irDigest": "fixture-ir", "checks": [], "samples": [
            {"time": index / 4, "requestedTime": index / 4, "reasons": ["time_coverage"], "foregroundFraction": .5,
             "edges": [], "layoutObjectIds": ["circle"]} for index in range(4)
        ]},
    })
    with session_scope() as session:
        session.add(RenderJobRecord(id=manifest.job_id, status="succeeded", quality="preview", created_at=now, updated_at=now,
                                    request_data={"manifest": manifest.model_dump(mode="json", by_alias=True)}, logs_path=str(path)))
    with TestClient(app) as client:
        yield client, manifest, path


def _response(frame="frame-2", node="circle"):
    output = {"status": "needs_revision", "issues": [{"type": "clipping", "frameId": frame, "nodeId": node,
               "severity": "medium", "description": "Inspect the clipped outline."}]}
    return io.BytesIO(json.dumps({"status": "completed", "output_text": json.dumps(output)}).encode())


def test_verified_frames_are_reviewed_once_and_saved_without_changing_manifest(export, monkeypatch):
    client, manifest, path = export
    url = f"/api/renders/{manifest.job_id}/vision-review"
    original = client.get(f"/api/renders/{manifest.job_id}/manifest").json()
    calls = []

    def provider(request, timeout):
        calls.append(json.loads(request.data))
        return _response()

    monkeypatch.setattr("app.ai.urllib.request.urlopen", provider)
    assert client.get(url).json()["review"] is None
    assert calls == []
    response = client.post(url, json={"objective": " Check the outline. "})
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["objective"] == "Check the outline."
    assert review["issues"][0]["time"] == .25
    assert review["artifactSha256"] == manifest.verification.sha256
    body, = calls
    text, *image_parts = body["input"][1]["content"]
    assert json.loads(text["text"])["objective"] == "Check the outline."
    assert body["text"]["format"]["strict"] is True and body["store"] is False
    for part, frame in zip(image_parts, review["frames"], strict=True):
        image = base64.b64decode(part["image_url"].split(",", 1)[1])
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
        assert hashlib.sha256(image).hexdigest() == frame["sha256"]
    assert client.post(url, json={"objective": "Check the outline."}).json() == review
    assert client.get(url).json()["review"] == review
    assert len(calls) == 1
    assert client.get(f"/api/renders/{manifest.job_id}/manifest").json() == original

    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(data)
    invalid = client.post(url, json={"objective": "A different check"})
    assert invalid.status_code == 422, invalid.text
    assert len(calls) == 1
    assert client.get(url).json()["review"] == review


def test_review_lease_blocks_concurrent_requests_and_releases_after_invalid_output(export, monkeypatch):
    client, manifest, _ = export
    url = f"/api/renders/{manifest.job_id}/vision-review"
    entered, finish = Event(), Event()

    def invalid_provider(request, timeout):
        entered.set()
        assert finish.wait(10)
        return _response(frame="unknown")

    monkeypatch.setattr("app.ai.urllib.request.urlopen", invalid_provider)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.post, url, json={})
        try:
            assert entered.wait(10)
            assert client.get(url).json()["running"] is True
            assert client.post(url, json={}).status_code == 409
        finally:
            finish.set()
        assert first.result(timeout=10).status_code == 503
    state = client.get(url).json()
    assert state["running"] is False and state["review"] is None
    monkeypatch.setattr("app.ai.urllib.request.urlopen", lambda request, timeout: _response())
    assert client.post(url, json={}).status_code == 200
    monkeypatch.delenv("MANIM_STUDIO_VISION_MODEL")
    state = client.get(url).json()
    assert state["available"] is False and state["review"] is not None


def test_ollama_review_sends_images_in_sample_order_with_local_schema(export, monkeypatch):
    client, manifest, _ = export
    monkeypatch.setenv("MANIM_STUDIO_VISION_PROVIDER", "ollama")
    monkeypatch.setenv("MANIM_STUDIO_OLLAMA_URL", "http://127.0.0.1:11434")

    def provider(request, timeout):
        assert request.full_url.endswith("/api/chat")
        assert request.get_header("Authorization") is None and timeout <= 90
        body = json.loads(request.data)
        assert body["format"]["required"] == ["status", "issues"]
        user = body["messages"][-1]
        assert [item["frameId"] for item in json.loads(user["content"])["frames"]] == [f"frame-{n}" for n in range(1, 5)]
        assert len(user["images"]) == 4
        assert all(base64.b64decode(image).startswith(b"\x89PNG") for image in user["images"])
        return io.BytesIO(json.dumps({"done": True, "message": {"content": '{"status":"clear","issues":[]}'}}).encode())

    monkeypatch.setattr("app.ai.urllib.request.urlopen", provider)
    response = client.post(f"/api/renders/{manifest.job_id}/vision-review", json={})
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "ollama" and response.json()["status"] == "clear"


def test_frame_selection_prioritizes_distinct_anomalies_and_reserves_the_ending():
    report = VisualReport(status="findings", checks=[], samples=[
        FrameSample(time=n, requestedTime=n, reasons=[], foregroundFraction=.1, edges=[]) for n in range(10)
    ], findings=[
        VisualFinding(code="visual.frame_edge", time=0, evidence="pixels", message="Edge", resolution="Inspect"),
        *[VisualFinding(code="visual.label_small", time=n, nodeId=f"label-{n}", evidence="native_bounds",
                       message="Small label", resolution="Inspect") for n in (2, 2, 3, 4)],
    ])
    assert [sample.time for sample in select_frames(report)] == [2, 3, 4, 9]
