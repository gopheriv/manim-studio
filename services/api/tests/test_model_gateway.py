from __future__ import annotations

import io
import json
import urllib.error
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import model_gateway
from app.ai import OpenAIResponsesProvider, llm_is_configured
from app.main import app


@pytest.fixture(autouse=True)
def clean_gateway(monkeypatch):
    for name in ("MANIM_STUDIO_LLM_MODEL", "MANIM_STUDIO_LLM_MODEL_FALLBACKS", "MANIM_STUDIO_REASONING_EFFORT",
                 "MANIM_STUDIO_OPENAI_BASE_URL", "MANIM_STUDIO_LLM_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    model_gateway.reset_for_tests()
    yield
    model_gateway.reset_for_tests()


def listing(*ids):
    return lambda request, timeout: io.BytesIO(json.dumps({"data": [{"id": item} for item in ids]}).encode())


def test_preferred_model_is_used_when_listed():
    with patch("app.model_gateway.urllib.request.urlopen", side_effect=listing("gpt-5", "gpt-6.1-sol")):
        resolution = model_gateway.resolve_openai_model()
    assert (resolution.model, resolution.verified, resolution.source) == ("gpt-6.1-sol", True, "listed")
    assert model_gateway.active_model() == "gpt-6.1-sol"


def test_first_listed_fallback_replaces_an_unavailable_preference(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL_FALLBACKS", "gpt-missing, gpt-5.1, gpt-5")
    with patch("app.model_gateway.urllib.request.urlopen", side_effect=listing("gpt-5", "gpt-5.1")):
        resolution = model_gateway.resolve_openai_model()
    assert (resolution.model, resolution.source) == ("gpt-5.1", "fallback")
    assert "gpt-6.1-sol" in resolution.detail
    assert OpenAIResponsesProvider().model == "gpt-5.1"


def test_unlisted_preference_without_fallback_is_reported(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL_FALLBACKS", "")
    with patch("app.model_gateway.urllib.request.urlopen", side_effect=listing("gpt-5")):
        resolution = model_gateway.resolve_openai_model()
    assert (resolution.model, resolution.verified, resolution.source) == ("gpt-6.1-sol", False, "not_listed")


def test_listing_failure_keeps_the_configured_model_unverified(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "custom-model")

    def fail(request, timeout):
        raise urllib.error.URLError("offline")

    with patch("app.model_gateway.urllib.request.urlopen", side_effect=fail):
        resolution = model_gateway.resolve_openai_model()
    assert (resolution.model, resolution.verified, resolution.source) == ("custom-model", False, "unverified")


def test_constructing_a_provider_makes_no_network_call():
    with patch("app.model_gateway.urllib.request.urlopen", side_effect=AssertionError("network")):
        assert OpenAIResponsesProvider().model == "gpt-6.1-sol"
    assert llm_is_configured()


def _completed(output: dict) -> io.BytesIO:
    return io.BytesIO(json.dumps({"status": "completed", "output_text": json.dumps(output)}).encode())


def test_requests_send_high_reasoning_and_a_reasoning_output_reserve():
    bodies = []

    def respond(request, timeout):
        bodies.append(json.loads(request.data))
        return _completed({"explanation": "ok", "parameterNotes": [], "caveats": []})

    component = {"id": "geometry.circle", "name": "Circle", "category": "Geometry", "description": "d", "kind": "circle",
                 "parameters": {}, "inputs": [], "outputs": [], "tags": [], "manimSymbols": [], "documentationRefs": []}
    with patch("app.ai.urllib.request.urlopen", side_effect=respond):
        OpenAIResponsesProvider().explain_node(component, {}, "q", [])
    assert bodies[0]["reasoning"] == {"effort": "high"}
    assert bodies[0]["max_output_tokens"] > 1400


def test_reasoning_rejection_retries_once_without_it_and_is_remembered():
    bodies = []

    def respond(request, timeout):
        body = json.loads(request.data)
        bodies.append(body)
        if "reasoning" in body:
            raise urllib.error.HTTPError(request.full_url, 400, "bad", {},
                                         io.BytesIO(b'{"error": {"message": "Unsupported parameter: reasoning.effort"}}'))
        return _completed({"explanation": "ok", "parameterNotes": [], "caveats": []})

    component = {"id": "geometry.circle", "name": "Circle", "category": "Geometry", "description": "d", "kind": "circle",
                 "parameters": {}, "inputs": [], "outputs": [], "tags": [], "manimSymbols": [], "documentationRefs": []}
    with patch("app.ai.urllib.request.urlopen", side_effect=respond):
        provider = OpenAIResponsesProvider(model="no-reasoning-model")
        provider.explain_node(component, {}, "q", [])
        provider.explain_node(component, {}, "q", [])
    assert ["reasoning" in body for body in bodies] == [True, False, False]


def test_reasoning_can_be_disabled(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_REASONING_EFFORT", "off")
    assert model_gateway.reasoning_for("gpt-6.1-sol") is None


def test_model_endpoint_reports_the_resolution():
    with patch("app.model_gateway.urllib.request.urlopen", side_effect=listing("gpt-5.2")), TestClient(app) as client:
        payload = client.get("/api/ai/model").json()
        health = client.get("/api/health").json()
    assert payload["llmModel"] == "gpt-5.2" and payload["source"] == "fallback"
    assert payload["llmModelPreferred"] == "gpt-6.1-sol" and payload["reasoningEffort"] == "high"
    assert health["llmModel"] == "gpt-5.2" and health["llmModelVerified"] is True


def test_repeated_or_concurrent_model_checks_reach_the_provider_at_most_once_a_minute(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    calls = []
    now = [1000.0]
    monkeypatch.setattr(model_gateway.time, "monotonic", lambda: now[0])

    def counted(request, timeout):
        calls.append(request.full_url)
        return listing("gpt-6.1-sol")(request, timeout)

    with patch("app.model_gateway.urllib.request.urlopen", side_effect=counted), TestClient(app) as client:
        with ThreadPoolExecutor(8) as pool:
            statuses = list(pool.map(lambda _i: client.get("/api/ai/model").status_code, range(8)))
        assert statuses == [200] * 8 and len(calls) == 1
        now[0] += 59
        assert client.get("/api/ai/model").json()["llmModelVerified"] is True and len(calls) == 1
        now[0] += 2
        client.get("/api/ai/model")
        assert len(calls) == 2
        # Model calls keep using the 10-minute cache.
        assert model_gateway.resolve_openai_model().model == "gpt-6.1-sol" and len(calls) == 2
