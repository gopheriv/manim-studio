"""Milestone 1 hardening tests: hosted AI quota accuracy, bounded provider reads, and remote renderer parity."""
from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from datetime import UTC, datetime
from email.message import Message
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import api_support, model_gateway, remote_renderer
from app.account_context import account_id
from app.account_quotas import preflight_ai_call, release_ai_call, reserve_ai_call
from app.ai import (
    _MAX_PROVIDER_RESPONSE_BYTES,
    CodexCliProvider,
    OllamaProvider,
    OpenAIResponsesProvider,
    ProviderHTTPError,
    ProviderUnavailable,
    _read_bounded_response,
    configured_provider,
    llm_is_configured,
)
from app.compiler import compile_analysis
from app.db import session_scope
from app.ir import migrate_editor_scene
from app.main import app
from app.manage_accounts import create_account
from app.models import AccountRecord, DailyUsageRecord
from app.pipeline.orchestrator import PipelineRequest
from app.remote_renderer import RendererUnavailable
from app.rendering import RenderJob, RenderManager
from app.routers import pipeline as pipeline_routes
from app.schemas import GeneratedGraphAddition, GraphRequest, NodeGraph, SceneConfig, TimelineEvent


@pytest.fixture
def hosted_accounts(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "pinned-model")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_BILLING_MODEL", "pinned-model")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "5")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY", "5000")
    monkeypatch.setenv("MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL", "8000")
    model_gateway._reasoning_rejected.clear()
    alice = create_account("alice", "alice password 1234")
    bob = create_account("bob", "bob password 1234")
    return alice, bob


def _usage_row(owner: str) -> DailyUsageRecord | None:
    day = datetime.now(UTC).date()
    with session_scope() as session:
        row = session.get(DailyUsageRecord, (owner, day))
        if row is None:
            return None
        session.expunge(row)
        return row


class _FakeHTTPResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit: int = -1) -> bytes:
        return self._payload if limit < 0 else self._payload[:limit]


def _make_request_body(model: str = "pinned-model") -> dict:
    return {
        "model": model,
        "store": False,
        "max_output_tokens": 200,
        "input": [{"role": "user", "content": "Draw a circle"}],
        "text": {"format": {"type": "json_schema", "name": "manim_graph_addition", "strict": True, "schema": {}}},
    }


def _http_error(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.openai.com/v1/responses", code, "Bad Request", Message(), io.BytesIO(body))


def test_preflight_ai_call_enforces_limits_without_mutating_usage(hosted_accounts, monkeypatch):
    alice, bob = hosted_accounts
    # Local mode (no account_id) is a no-op.
    preflight_ai_call("unpinned-model")

    token = account_id.set(alice)
    try:
        preflight_ai_call("pinned-model")
        assert _usage_row(alice) is None  # No row created or incremented.

        with pytest.raises(HTTPException) as bad_model:
            preflight_ai_call("wrong-model")
        assert bad_model.value.status_code == 503

        # Daily call limit enforced without mutating usage.
        monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "1")
        reservation = reserve_ai_call("pinned-model", 100, 100)
        assert reservation is not None
        with pytest.raises(HTTPException, match="daily AI request limit"):
            preflight_ai_call("pinned-model")
        row = _usage_row(alice)
        assert row is not None and row.ai_calls == 1 and row.reserved_microusd == 200

        # Daily per-account microUSD limit enforced.
        monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "5")
        monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY", "200")
        with pytest.raises(HTTPException, match="your daily AI budget"):
            preflight_ai_call("pinned-model")

        # Shared daily budget limit enforced before creating a row for bob.
        monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY", "5000")
        monkeypatch.setenv("MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL", "200")
    finally:
        account_id.reset(token)

    token = account_id.set(bob)
    try:
        with pytest.raises(HTTPException, match="shared AI budget"):
            preflight_ai_call("pinned-model")
        assert _usage_row(bob) is None
    finally:
        account_id.reset(token)

    # Disabled account rejected with 403.
    with session_scope() as session:
        session.get(AccountRecord, bob).disabled = True
    token = account_id.set(bob)
    try:
        with pytest.raises(HTTPException) as disabled:
            preflight_ai_call("pinned-model")
        assert disabled.value.status_code == 403
    finally:
        account_id.reset(token)


def test_release_ai_call_reverses_reservation_and_clamps_at_zero(hosted_accounts):
    alice, _ = hosted_accounts
    # No-op without account or reservation.
    release_ai_call(None, "pinned-model")

    token = account_id.set(alice)
    try:
        reservation = reserve_ai_call("pinned-model", 100, 300)
        row = _usage_row(alice)
        assert row is not None and row.ai_calls == 1 and row.reserved_microusd == 400

        release_ai_call(reservation, "pinned-model")
        row = _usage_row(alice)
        assert row is not None and row.ai_calls == 0 and row.reserved_microusd == 0

        # Releasing again clamps safely at 0.
        release_ai_call(reservation, "pinned-model")
        row = _usage_row(alice)
        assert row is not None and row.ai_calls == 0 and row.reserved_microusd == 0
    finally:
        account_id.reset(token)


def test_openai_request_charges_once_across_input_tokens_and_reasoning_retry(hosted_accounts, monkeypatch):
    alice, _ = hosted_accounts
    monkeypatch.setenv("MANIM_STUDIO_REASONING_OUTPUT_TOKENS", "0")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "2")
    provider = OpenAIResponsesProvider("pinned-model")

    calls: list[tuple[str, dict]] = []

    def fake_urlopen(request, timeout):
        endpoint = request.full_url.rsplit("/", 1)[-1]
        body = json.loads(request.data.decode("utf-8"))
        calls.append((endpoint, body))
        if endpoint == "input_tokens":
            return _FakeHTTPResponse(json.dumps({"input_tokens": 50}).encode("utf-8"))
        if "reasoning" in body:
            raise _http_error(400, json.dumps({"error": {"message": "Unsupported parameter: reasoning"}}).encode("utf-8"))
        return _FakeHTTPResponse(json.dumps({
            "status": "completed",
            "usage": {"input_tokens": 50, "output_tokens": 25},
            "output_text": json.dumps({"ok": True}),
        }).encode("utf-8"))

    token = account_id.set(alice)
    try:
        with patch("app.ai.urllib.request.urlopen", side_effect=fake_urlopen):
            result = provider._request_json(_make_request_body())
        assert result == {"ok": True}
        assert [endpoint for endpoint, _ in calls] == ["input_tokens", "responses", "responses"]
        assert "reasoning" in calls[1][1] and "reasoning" not in calls[2][1]

        # Only 1 logical AI call counted despite input_tokens + 400 reasoning fallback retry!
        row = _usage_row(alice)
        assert row is not None and row.ai_calls == 1 and row.reserved_microusd == 75

        # A second logical call succeeds and reaches the 2-calls/day limit.
        calls.clear()
        with patch("app.ai.urllib.request.urlopen", side_effect=fake_urlopen):
            provider._request_json(_make_request_body())
        row = _usage_row(alice)
        assert row is not None and row.ai_calls == 2 and row.reserved_microusd == 150

        # A third logical call is stopped by preflight BEFORE hitting responses/input_tokens.
        calls.clear()
        with pytest.raises(HTTPException, match="daily AI request limit"), \
                patch("app.ai.urllib.request.urlopen", side_effect=fake_urlopen):
            provider._request_json(_make_request_body())
        assert calls == []
    finally:
        account_id.reset(token)


def test_read_bounded_response_and_provider_size_caps(monkeypatch):
    class ZeroArgStream:
        def __init__(self, data: bytes) -> None:
            self.data = data

        def read(self) -> bytes:
            return self.data

    assert _read_bounded_response(ZeroArgStream(b"hello"), 5) == b"hello"
    with pytest.raises(ProviderUnavailable, match="exceeded 5 bytes"):
        _read_bounded_response(ZeroArgStream(b"hello!"), 5)

    class BoundedStream:
        def __init__(self, data: bytes) -> None:
            self.data = data
            self.requested: int | None = None

        def read(self, size: int) -> bytes:
            self.requested = size
            return self.data[:size]

    stream = BoundedStream(b"abcd")
    assert _read_bounded_response(stream, 4) == b"abcd"
    assert stream.requested == 5

    oversized = BoundedStream(b"a" * 100)
    with pytest.raises(ProviderUnavailable, match="exceeded 10 bytes"):
        _read_bounded_response(oversized, 10)
    assert oversized.requested == 11

    # Provider caps at _MAX_PROVIDER_RESPONSE_BYTES (16 MiB) for both OpenAI and Ollama.
    assert _MAX_PROVIDER_RESPONSE_BYTES == 16 * 1024 * 1024
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "gpt-5.4")
    openai_provider = OpenAIResponsesProvider()

    with patch("app.ai._MAX_PROVIDER_RESPONSE_BYTES", 32):
        with patch("app.ai.urllib.request.urlopen", return_value=_FakeHTTPResponse(b'{"x": "' + b"a" * 64 + b'"}')), \
                pytest.raises(ProviderUnavailable, match="exceeded 32 bytes"):
            openai_provider._post_json("responses", {})

        huge_err = _http_error(502, b'{"error": {"message": "' + b"e" * 64 + b'"}}')
        with patch("app.ai.urllib.request.urlopen", side_effect=huge_err), \
                pytest.raises(ProviderHTTPError) as raised:
            openai_provider._post_json("responses", {})
        assert raised.value.status == 502 and raised.value.detail == ""

    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "llama3.1")
    ollama_provider = OllamaProvider()
    with patch("app.ai._MAX_PROVIDER_RESPONSE_BYTES", 32):
        with patch("app.ai.urllib.request.urlopen", return_value=_FakeHTTPResponse(b'{"x": "' + b"a" * 64 + b'"}')), \
                pytest.raises(ProviderUnavailable, match="exceeded 32 bytes"):
            ollama_provider._request_json(_make_request_body("llama3.1"))

        huge_ollama_err = _http_error(500, b'{"error": "' + b"e" * 64 + b'"}')
        with patch("app.ai.urllib.request.urlopen", side_effect=huge_ollama_err), \
                pytest.raises(ProviderUnavailable, match=r"Ollama returned HTTP 500\."):
            ollama_provider._request_json(_make_request_body("llama3.1"))


def test_require_render_backend_parity_and_endpoints(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    # Local mode checks importlib.util.find_spec("manim").
    monkeypatch.setenv("MANIM_STUDIO_RENDER_QUEUE", "local")
    with patch.object(importlib.util, "find_spec", return_value=None), pytest.raises(HTTPException) as missing_manim:
        api_support.require_render_backend()
    assert missing_manim.value.status_code == 503 and "ManimCE is not installed" in missing_manim.value.detail

    with patch.object(importlib.util, "find_spec", return_value=object()):
        api_support.require_render_backend()

    # Remote mode checks require_available_renderer() regardless of local manim.
    monkeypatch.setenv("MANIM_STUDIO_RENDER_QUEUE", "remote")
    remote_renderer.forget_status()
    with patch.object(importlib.util, "find_spec", return_value=None):
        with patch("app.remote_renderer.require_available_renderer", side_effect=RendererUnavailable("No renderer is connected yet.")), \
                pytest.raises(HTTPException) as offline:
            api_support.require_render_backend()
        assert offline.value.status_code == 503 and "No renderer is connected yet." in offline.value.detail

        with patch("app.remote_renderer.require_available_renderer", return_value=object()):
            api_support.require_render_backend()

    # Exercise POST /api/ai/proposal-runs/{run_id}/render and pipeline build_tools().render() in remote mode without local manim.
    addition = GeneratedGraphAddition.model_validate({
        "nodes": [{"id": "circle", "componentId": "geometry.circle"}, {"id": "draw", "componentId": "animation.create"}],
        "edges": [{"source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
        "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
        "summary": "Draw a circle.",
    })
    provider = Mock()
    provider.generate.return_value = addition
    run_id = str(uuid4())

    fake_manager = RenderManager(queue_mode="local")
    fake_manager.create = lambda *args, **kwargs: RenderJob(
        id=str(uuid4()), status="queued", stage="queued", message="Queued.",
        created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
    )
    try:
        with patch("app.api_support.render_manager", fake_manager), \
                patch("app.routers.ai.configured_provider", return_value=provider), \
                patch.object(importlib.util, "find_spec", return_value=None), \
                TestClient(app) as client:
            proposal = client.post("/api/ai/proposals", json={"mode": "generate", "graph": {}, "prompt": "Draw a circle"},
                                   headers={"X-Proposal-Run-ID": run_id})
            assert proposal.status_code == 200, proposal.text

            with patch("app.remote_renderer.require_available_renderer", side_effect=RendererUnavailable("Cannot reach your renderer.")):
                unavailable = client.post(f"/api/ai/proposal-runs/{run_id}/render")
            assert unavailable.status_code == 503 and "Cannot reach your renderer." in unavailable.json()["detail"]

            with patch("app.remote_renderer.require_available_renderer", return_value=object()):
                accepted = client.post(f"/api/ai/proposal-runs/{run_id}/render")
            assert accepted.status_code == 202, accepted.text

            # Pipeline build_tools().render() also honours remote mode without local manim.
            scene = GraphRequest(
                graph=NodeGraph.model_validate(proposal.json()["graph"]),
                timeline=[TimelineEvent.model_validate(item) for item in proposal.json()["timeline"]],
                scene=SceneConfig(),
            )
            analysis = migrate_editor_scene(scene.graph, scene.timeline, scene.scene)
            compiled = compile_analysis(analysis)
            tools = pipeline_routes.build_tools(PipelineRequest(graph=scene.graph, prompt="Draw a circle"), provider)

            with patch("app.remote_renderer.require_available_renderer", side_effect=RendererUnavailable("Cannot reach your renderer.")), \
                    pytest.raises(HTTPException) as pipe_unavailable:
                tools.render(scene, compiled, analysis)
            assert pipe_unavailable.value.status_code == 503 and "Cannot reach your renderer." in pipe_unavailable.value.detail

            with patch("app.remote_renderer.require_available_renderer", return_value=object()):
                job_id = tools.render(scene, compiled, analysis)
            assert isinstance(job_id, str) and job_id
    finally:
        fake_manager.executor.shutdown(wait=True, cancel_futures=True)


def test_empty_and_whitespace_ai_env_vars_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_PIPELINE_VISION", "on")
    monkeypatch.delenv("MANIM_STUDIO_VISION_PROVIDER", raising=False)
    monkeypatch.delenv("MANIM_STUDIO_VISION_MODEL", raising=False)

    for blank in ("", "   "):
        monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", blank)
        monkeypatch.setenv("MANIM_STUDIO_OPENAI_BASE_URL", blank)
        monkeypatch.setenv("MANIM_STUDIO_OLLAMA_URL", blank)
        monkeypatch.setenv("MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS", blank)
        monkeypatch.setenv("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS", blank)
        monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "llama3.1")

        assert model_gateway.openai_base_url() == "https://api.openai.com/v1"
        assert llm_is_configured() is True
        provider = configured_provider()
        assert isinstance(provider, OpenAIResponsesProvider)
        assert provider.base_url == "https://api.openai.com/v1"
        assert pipeline_routes.pipeline_vision_settings() == ("openai", model_gateway.active_model())

        ollama = OllamaProvider()
        assert ollama.base_url == "http://127.0.0.1:11434"
        assert ollama.timeout_seconds == 300

        with patch("app.ai._codex_cli_executable", return_value="codex.exe"), \
                patch("app.ai._codex_cli_authenticated", return_value=True):
            codex = CodexCliProvider()
            assert codex.timeout_seconds == 300

    monkeypatch.setenv("MANIM_STUDIO_OPENAI_BASE_URL", "  https://api.example.test/v1/  ")
    monkeypatch.setenv("MANIM_STUDIO_OLLAMA_URL", "  http://127.0.0.1:11434/  ")
    assert model_gateway.openai_base_url() == "https://api.example.test/v1"
    assert OllamaProvider("llama3.1").base_url == "http://127.0.0.1:11434"
