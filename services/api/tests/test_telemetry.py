from __future__ import annotations

import io
import json
from unittest import TestCase
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.ai import OpenAIResponsesProvider, ProviderUnavailable
from app.main import app
from app.telemetry import logger


@pytest.fixture
def telemetry_records():
    with TestCase().assertLogs(logger, level="INFO") as captured:
        yield captured.records


def test_proposal_correlates_real_validation_and_safe_provider_usage(telemetry_records, monkeypatch):
    output = {
        "nodes": [
            {"id": "private-node-id", "componentId": "geometry.circle", "parameters": []},
            {"id": "draw", "componentId": "animation.create", "parameters": []},
        ],
        "edges": [{"source": "private-node-id", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
        "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
        "summary": "Private generated explanation",
    }
    payload = {"status": "completed", "output_text": json.dumps(output),
               "usage": {"input_tokens": 137, "output_tokens": 47, "extra": "private usage detail"}}
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    provider = OpenAIResponsesProvider(model="fixture-model")
    with patch("app.routers.ai.configured_provider", return_value=provider), patch(
        "app.ai.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(payload).encode()),
    ):
        response = TestClient(app).post("/api/ai/proposals", json={
            "mode": "generate", "graph": {}, "prompt": "Draw and animate a circle. Private prompt marker.",
        }, headers={"Origin": "http://127.0.0.1:5173", "X-Request-ID": "untrusted-request-id"})

    assert response.status_code == 200, response.text
    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32 and int(request_id, 16) > 0
    assert {header.strip() for header in response.headers["access-control-expose-headers"].split(",")} == {"X-Request-ID", "X-Next-Cursor"}
    records = [json.loads(record.getMessage()) for record in telemetry_records]
    assert {event["request_id"] for event in records} == {request_id}
    stages = {event["stage"] for event in records if event["event"] == "stage"}
    assert {"retrieval", "model_generation", "ir_validation", "compilation", "patch_validation"} <= stages
    assert [event for event in records if event["event"] == "model_usage"] == [{
        "event": "model_usage", "provider": "openai", "input_tokens": 137,
        "output_tokens": 47, "request_id": request_id,
    }]
    assert records[-1]["route"] == "/api/ai/proposals" and records[-1]["status"] == 200
    assert all(event.get("duration_ms", 0) >= 0 for event in records)
    for text in ("private-node-id", "Private generated explanation", "Private prompt marker",
                 "private usage detail", "untrusted-request-id", "private-key", "fixture-model"):
        assert text not in json.dumps(records)


def test_failures_log_classification_and_route_template_without_private_details(telemetry_records):
    client = TestClient(app)
    with patch("app.routers.ai.configured_provider", side_effect=ProviderUnavailable("private provider error")):
        unavailable = client.post("/api/ai/proposals", json={
            "mode": "generate", "graph": {}, "prompt": "Draw and animate a circle",
        })
    missing = client.get("/api/renders/private-job-value?key=private-query")
    invalid = client.post("/api/graphs/compile", json={
        "graph": {"nodes": [{"id": "private-node", "componentId": "private.invalid_component"}]},
    })

    assert unavailable.status_code == 503
    assert missing.status_code == 404
    assert invalid.status_code == 200 and not invalid.json()["valid"]
    request_ids = {response.headers["x-request-id"] for response in (unavailable, missing, invalid)}
    assert len(request_ids) == 3
    records = [json.loads(record.getMessage()) for record in telemetry_records]
    assert {event["request_id"] for event in records} == request_ids
    assert any(event.get("stage") == "model_generation" and event.get("error_type") == "ProviderUnavailable" for event in records)
    assert any(event.get("stage") == "ir_validation" and event.get("outcome") == "invalid" for event in records)
    assert any(event.get("route") == "/api/renders/{job_id}" and event["status"] == 404 for event in records)
    assert "private" not in json.dumps(records)
