"""Regression coverage for the trusted editor-to-preview cache scope."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.routers import graphs
from app.schemas import PreviewFrameRequest

PROJECT = "4b7311e3-4472-43c9-8154-ee87b3625bbe"
CODE = "# Unexecuted compiled-source test fixture.\n"


def _request(**fields: object) -> PreviewFrameRequest:
    return PreviewFrameRequest.model_validate({
        "graph": {"nodes": [], "edges": []},
        "rendererBackend": "cairo",
        **fields,
    })


def _local(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_PREVIEW_SECTIONS", "1")
    manager = SimpleNamespace(queue_mode="local", timeout_seconds=120, preview_frame=Mock(return_value=(b"fixture-image", 14)))
    monkeypatch.setattr(graphs.api_support, "render_manager", manager)
    monkeypatch.setattr(graphs, "admit_preview", lambda: None)
    monkeypatch.setattr(graphs, "remote_queue", lambda: False)
    monkeypatch.setattr(graphs, "hosted_mode", lambda: False)
    monkeypatch.setattr(graphs, "sandbox_required", lambda: False)
    monkeypatch.setattr(graphs, "renderer_role", lambda: False)
    monkeypatch.setattr(graphs.animation_engine, "compile", Mock(return_value=SimpleNamespace(
        valid=True, code=CODE, ir_digest="fixture", compiler_version="fixture",
        render_profile=None, source_map=[],
    )))
    return manager


def test_only_a_real_saved_scene_creates_section_scope(monkeypatch):
    manager = _local(monkeypatch)
    lookup = Mock(return_value=SimpleNamespace(scenes=[SimpleNamespace(id="stored-scene")]))
    monkeypatch.setattr(graphs, "get_project", lookup)
    result = graphs.preview_frame(_request(projectId=PROJECT.upper(), sceneId="stored-scene"))
    assert result.status_code == 200
    lookup.assert_called_once_with(PROJECT)
    options = manager.preview_frame.call_args.kwargs
    assert options["section_scope"] == (PROJECT, "stored-scene")
    assert options["compiled_source_hash"] == hashlib.sha256(CODE.encode("utf-8")).hexdigest()

    for fields in ({}, {"projectId": "new:draft", "sceneId": "stored-scene"},
                   {"projectId": PROJECT, "sceneId": "unauthorized-scene"}):
        graphs.preview_frame(_request(**fields))
        assert "section_scope" not in manager.preview_frame.call_args.kwargs

    # A missing or unowned project doesn't use a saved namespace or break a self-contained preview.
    lookup.return_value = None
    assert graphs.preview_frame(_request(projectId=PROJECT, sceneId="stored-scene")).status_code == 200
    assert "section_scope" not in manager.preview_frame.call_args.kwargs


def test_default_preview_skips_saved_project_lookup(monkeypatch):
    manager = _local(monkeypatch)
    monkeypatch.delenv("MANIM_STUDIO_PREVIEW_SECTIONS")
    lookup = Mock()
    monkeypatch.setattr(graphs, "get_project", lookup)
    assert graphs.preview_frame(_request(projectId=PROJECT, sceneId="stored-scene")).status_code == 200
    lookup.assert_not_called()
    assert "section_scope" not in manager.preview_frame.call_args.kwargs


@pytest.mark.parametrize("reason", ["hosted_mode", "renderer_role", "sandbox_required", "queue"])
def test_protected_contexts_never_get_local_preview_metadata(monkeypatch, reason):
    manager = _local(monkeypatch)
    lookup = Mock()
    monkeypatch.setattr(graphs, "get_project", lookup)
    if reason == "queue":
        manager.queue_mode = "celery"
    else:
        monkeypatch.setattr(graphs, reason, lambda: True)
    graphs.preview_frame(_request(projectId=PROJECT, sceneId="stored-scene"))
    assert "section_scope" not in manager.preview_frame.call_args.kwargs
    assert "compiled_source_hash" not in manager.preview_frame.call_args.kwargs
    lookup.assert_not_called()


def test_peer_payload_keeps_legacy_preview_schema(monkeypatch):
    _local(monkeypatch)
    peer = SimpleNamespace(preview_frame=Mock(return_value=(b"fixture-image", {})))
    monkeypatch.setattr(graphs, "require_available_renderer", lambda: peer)
    monkeypatch.setattr(graphs, "remote_queue", lambda: True)
    graphs.preview_frame(_request(projectId=PROJECT, sceneId="stored-scene"))
    payload = peer.preview_frame.call_args.args[0]
    assert set(payload) == {"graph", "timeline", "scene", "time", "rendererBackend"}
