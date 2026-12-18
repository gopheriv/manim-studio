"""Fail closed for uploaded audio without touching media, dispatching, or changing trusted local audio."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import api_support
from app.audio_policy import AUDIO_PROCESSING_UNAVAILABLE, AUDIO_RENDER_UNAVAILABLE, render_audio_blocked
from app.db import dispose_engines, session_scope
from app.main import app
from app.manage_accounts import create_account
from app.models import ProjectRecord, RenderJobRecord, RenderSlotRecord
from app.remote_rendering import RemoteRenderRunner, _Stop
from app.rendering import RenderManager, _ActiveJob
from app.rendering.finalizer import AudioFinalizationError
from app.schemas import AudioClip
from app.services import audio

ORIGIN = "https://studio.example.test"
PASSWORD = "fictional audio test password"
ROOT = Path(__file__).resolve().parents[3]
CLIP = {"id": "audio-1", "label": "Narration", "kind": "voiceover", "assetId": "audio-file", "muted": False}


@pytest.fixture(autouse=True)
def isolated_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "true")
    monkeypatch.setenv("MANIM_STUDIO_ROLE", "studio")
    monkeypatch.delenv("MANIM_STUDIO_RENDER_SANDBOX", raising=False)
    monkeypatch.delenv("MANIM_STUDIO_REDIS_RATE_LIMITS", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MANIM_STUDIO_DATABASE_URL", raising=False)
    monkeypatch.setattr("app.hosted_controls._SlidingWindow.admit", lambda _self, _name, _client: None)
    yield
    dispose_engines()


def unexpected():
    return Mock(side_effect=AssertionError("Blocked operation must never be reached"))


def test_hosted_http_refuses_audio_before_asset_loading_or_dispatch(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    owner = create_account("hosted-audio", PASSWORD)
    manager = RenderManager(queue_mode="remote")
    monkeypatch.setattr(api_support, "render_manager", manager)
    probes, synthesis, peer, dispatch = [unexpected() for _ in range(4)]
    monkeypatch.setattr("app.routers.audio.probe_audio_file", probes)
    monkeypatch.setattr("app.routers.audio.synthesize_speech", synthesis)
    monkeypatch.setattr("app.routers.renders.get_project", peer)
    monkeypatch.setattr(manager, "_submit_local", dispatch)
    monkeypatch.setattr("app.routers.audio.get_project", unexpected())
    try:
        client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        login = client.post("/api/session/login", json={"username": "hosted-audio", "password": PASSWORD})
        assert login.status_code == 200 and login.json()["account"]["id"] == owner
        client.headers["X-CSRF-Token"] = login.json()["csrfToken"]
        caps = client.get("/api/audio/capabilities")
        assert caps.status_code == 200 and caps.json()["disabledReason"] == AUDIO_PROCESSING_UNAVAILABLE
        assert not caps.json()["ffmpegAvailable"]
        assert all(not provider["available"] for provider in caps.json()["providers"].values())

        project = str(uuid4())
        for request in (client.get(f"/api/projects/{project}/assets/{uuid4()}/probe"),
                        client.post(f"/api/projects/{project}/audio/tts", json={"text": "No provider call."})):
            assert request.status_code == 403 and request.json()["detail"] == AUDIO_PROCESSING_UNAVAILABLE
        response = client.post("/api/renders", json={"graph": {"nodes": [], "edges": []}, "audioTracks": [CLIP]},
                               headers={"Idempotency-Key": "untrusted-audio-replay"})
        assert response.status_code == 422 and response.json()["detail"] == AUDIO_RENDER_UNAVAILABLE
        for call in (probes, synthesis, peer, dispatch):
            call.assert_not_called()
    finally:
        manager.shutdown()


def test_hosted_all_muted_clips_can_still_queue_an_intentionally_silent_render(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    create_account("hosted-muted", PASSWORD)
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(api_support, "render_manager", manager)
    dispatch = Mock()
    monkeypatch.setattr(manager, "_submit_local", dispatch)
    try:
        client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        login = client.post("/api/session/login", json={"username": "hosted-muted", "password": PASSWORD})
        assert login.status_code == 200
        client.headers["X-CSRF-Token"] = login.json()["csrfToken"]
        example = json.loads((ROOT / "examples/geometry_circle.json").read_bytes())
        example["id"] = str(uuid4())
        saved = client.post("/api/projects", json=example)
        assert saved.status_code == 201, saved.text
        project = saved.json()["id"]
        # Ordinary asset storage stays opaque. No parser runs even with an audio filename.
        upload = client.post(f"/api/projects/{project}/assets", files={"file": ("fixture.wav", b"opaque fixture", "audio/wav")})
        assert upload.status_code == 201, upload.text
        data = {field: example[field] for field in ("graph", "timeline", "scene")}
        reply = client.post("/api/renders", json={**data, "projectId": project, "audioTracks": [
            {**CLIP, "assetId": upload.json()["id"], "muted": True},
        ]})
        assert reply.status_code == 202, reply.text
        dispatch.assert_called_once_with(reply.json()["id"])
    finally:
        manager.shutdown()


def _legacy_job(manager, *, owner=None, running=False, remote=False, raw_tracks=None,
                project_id=None, metadata_project_id=None) -> tuple[str, Path]:
    identifier = str(uuid4())
    folder = manager._job_dir(identifier)
    folder.mkdir(parents=True)
    (folder / "scene.py").write_text("# Never imported in these tests.\n", encoding="utf-8")
    now = datetime.now(UTC)
    meta = {"audioTracks": [CLIP] if raw_tracks is None else raw_tracks,
            "executionTarget": "remote" if remote else "local"}
    if remote and running:
        meta["remoteJobId"] = "previous-remote-id"
    if metadata_project_id:
        meta["projectId"] = metadata_project_id
    with session_scope() as session:
        session.add(RenderJobRecord(id=identifier, status="running" if running else "queued", quality="preview",
                                    created_at=now, updated_at=now, owner_id=owner, project_id=project_id,
                                    request_data=meta, logs_path=str(folder / "render.log")))
        if owner and not remote:
            session.add(RenderSlotRecord(id=identifier, account_id=owner, expires_at=now + timedelta(minutes=5)))
    return identifier, folder


@pytest.mark.parametrize("mode,owned", [("hosted", False), ("local", True)])
def test_legacy_native_jobs_fail_before_any_media_preparation(monkeypatch, mode, owned):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", mode)
    owner = create_account("legacy-native", PASSWORD) if owned else None
    manager = RenderManager(queue_mode="worker")
    job, folder = _legacy_job(manager, owner=owner, running=True)
    materialize, engine, process, foreground = [unexpected() for _ in range(4)]
    monkeypatch.setattr(manager.finalizer, "materialize_audio", materialize)
    monkeypatch.setattr(manager._warm_pool, "foreground", foreground)
    monkeypatch.setattr("app.rendering.runner.get_engine", engine)
    monkeypatch.setattr("app.rendering.subprocess.Popen", process)
    try:
        manager._runner.run(job, "preview", _ActiveJob())
        current = manager.get(job)
        assert current.status == "failed" and current.message == AUDIO_RENDER_UNAVAILABLE
        assert not (folder / "audio_inputs").exists() and not (folder / "output.mp4").exists()
        assert not list(folder.glob("media-*"))
        with session_scope() as session:
            assert session.get(RenderSlotRecord, job) is None
        for call in (materialize, engine, process, foreground):
            call.assert_not_called()
    finally:
        manager.shutdown()


def test_legacy_queued_audio_never_publishes_a_celery_task(monkeypatch):
    owner = create_account("legacy-celery", PASSWORD)
    manager = RenderManager(queue_mode="celery")
    job, _ = _legacy_job(manager, owner=owner, raw_tracks=[{**CLIP, "muted": "true"}])
    send = unexpected()
    monkeypatch.setattr("app.celery_app.celery_app.send_task", send)
    try:
        assert not manager._dispatch_celery(job)
        assert manager.get(job).status == "failed" and manager.get(job).message == AUDIO_RENDER_UNAVAILABLE
        with session_scope() as session:
            assert session.get(RenderSlotRecord, job) is None
        send.assert_not_called()
    finally:
        manager.shutdown()


@pytest.mark.parametrize("already_submitted", [False, True])
def test_legacy_remote_jobs_fail_before_any_peer_io_or_materialization(monkeypatch, already_submitted):
    owner = create_account("legacy-remote", PASSWORD)
    manager = RenderManager(queue_mode="remote")
    job, folder = _legacy_job(manager, owner=owner, running=already_submitted, remote=True)
    peer, materialize = unexpected(), unexpected()
    monkeypatch.setattr(manager.finalizer, "materialize_audio", materialize)
    runner = RemoteRenderRunner(manager, client_factory=peer)
    try:
        if already_submitted:
            client = Mock()
            with pytest.raises(_Stop):
                runner._collect(job, client, "previous-remote-id", _ActiveJob())
            assert not client.mock_calls
        else:
            runner.run(job, _ActiveJob())
        current = manager.get(job)
        assert current.status == "failed" and current.message == AUDIO_RENDER_UNAVAILABLE
        peer.assert_not_called()
        materialize.assert_not_called()
        assert not (folder / "audio_inputs").exists() and not (folder / "output.mp4").exists()
    finally:
        manager.shutdown()


def test_service_and_finalizer_refuse_processing_without_touching_media(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_RENDER_SANDBOX", "required")
    manager = RenderManager(queue_mode="local")
    source, output = tmp_path / "never-read", tmp_path / "never-written"
    clip = AudioClip.model_validate(CLIP)
    tool, provider, mux = unexpected(), unexpected(), unexpected()
    monkeypatch.setattr(audio, "_tool", tool)
    monkeypatch.setattr(audio, "_synthesize_openai", provider)
    monkeypatch.setattr("app.rendering.finalizer.mux_audio_tracks", mux)
    try:
        with pytest.raises(audio.AudioServiceError, match="audio processing is disabled"):
            audio.probe_audio_file(source)
        with pytest.raises(audio.AudioServiceError, match="audio processing is disabled"):
            audio.synthesize_speech("No provider call.", provider="openai", dest_dir=output)
        with pytest.raises(audio.AudioServiceError, match="Audio export is disabled"):
            audio.mux_audio_tracks(source, [(clip, source)], output)
        with pytest.raises(AudioFinalizationError, match="Audio export is disabled"):
            manager.finalizer.materialize_audio(str(uuid4()), [clip], output)
        with pytest.raises(AudioFinalizationError, match="Audio export is disabled"):
            manager.finalizer.finalize(job_dir=tmp_path, output_path=output, clips=[clip],
                                       materialized=[(clip, source)], timeout=1, verify_timeout=1)
        assert not output.exists()
        for call in (tool, provider, mux):
            call.assert_not_called()
    finally:
        manager.shutdown()


def test_mute_policy_preserves_local_behavior_and_requires_unambiguous_mute():
    assert not render_audio_blocked([CLIP])
    assert render_audio_blocked([CLIP], owner_id="former-hosted-owner")
    assert render_audio_blocked({"muted": True}, owner_id="former-hosted-owner")
    assert render_audio_blocked([{"muted": "true"}], owner_id="former-hosted-owner")
    assert not render_audio_blocked([{**CLIP, "muted": True}], owner_id="former-hosted-owner")


def _retained_owned_project() -> str:
    owner = create_account("previous-hosted-project", PASSWORD)
    project = str(uuid4())
    now = datetime.now(UTC)
    with session_scope() as session:
        session.add(ProjectRecord(id=project, name="Previously hosted", schema_version="1.0.0", document={},
                                  created_at=now, updated_at=now, owner_id=owner))
    return project


def test_local_http_refuses_audio_for_a_retained_account_owned_project(monkeypatch):
    project = _retained_owned_project()
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(api_support, "render_manager", manager)
    asset_lookup, render_lookup, synthesis, decoder, queue = [unexpected() for _ in range(5)]
    monkeypatch.setattr("app.routers.audio.get_project", asset_lookup)
    monkeypatch.setattr("app.routers.renders.get_project", render_lookup)
    monkeypatch.setattr("app.routers.audio.synthesize_speech", synthesis)
    monkeypatch.setattr("app.routers.audio.probe_audio_file", decoder)
    monkeypatch.setattr(manager, "create", queue)

    try:
        client = TestClient(app)
        for reply in (client.get(f"/api/projects/{project}/assets/{uuid4()}/probe"),
                      client.post(f"/api/projects/{project}/audio/tts", json={"text": "Fixture narration."})):
            assert reply.status_code == 403 and reply.json()["detail"] == AUDIO_PROCESSING_UNAVAILABLE
        reply = client.post("/api/renders", json={"projectId": project, "graph": {"nodes": [], "edges": []}, "audioTracks": [CLIP]})
        assert reply.status_code == 422 and reply.json()["detail"] == AUDIO_RENDER_UNAVAILABLE
        for call in (asset_lookup, render_lookup, synthesis, decoder, queue):
            call.assert_not_called()
    finally:
        manager.shutdown()


@pytest.mark.parametrize(("mode", "metadata_only"), [("local", False), ("local", True), ("worker", False), ("celery", False), ("remote", False), ("remote", True)])
def test_ownerless_legacy_job_cannot_process_audio_from_retained_owned_project(monkeypatch, mode, metadata_only):
    project = _retained_owned_project()
    manager = RenderManager(queue_mode=mode)
    job, folder = _legacy_job(manager, remote=mode == "remote", project_id=None if metadata_only else project,
                              metadata_project_id=project if metadata_only else None)
    monkeypatch.setenv("MANIM_STUDIO_WARM_RENDERER", "1")
    process, send, peer, materialize, foreground = [unexpected() for _ in range(5)]
    monkeypatch.setattr(manager._warm_pool, "foreground", foreground)
    monkeypatch.setattr(manager.finalizer, "materialize_audio", materialize)
    monkeypatch.setattr("app.rendering.subprocess.Popen", process)
    monkeypatch.setattr("app.celery_app.celery_app.send_task", send)

    try:
        if mode == "remote":
            RemoteRenderRunner(manager, client_factory=peer).run(job, _ActiveJob())
        elif mode == "celery":
            assert not manager._dispatch_celery(job)
        else:
            manager._runner.run(job, "preview", _ActiveJob())
        final = manager.get(job)
        assert final.status == "failed" and final.message == AUDIO_RENDER_UNAVAILABLE
        assert not (folder / "audio_inputs").exists() and not (folder / "output.mp4").exists()
        for call in (process, send, peer, materialize, foreground):
            call.assert_not_called()
    finally:
        manager.shutdown()
