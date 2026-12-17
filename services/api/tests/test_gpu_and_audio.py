"""Tests for GPU/OpenGL backend selection, live local renderer config, audio TTS/probing, FFmpeg muxing, and subtitles."""
from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import api_support, remote_renderer
from app.artifact_storage import create_artifact_store
from app.config import reset_settings_cache
from app.db import dispose_engines
from app.engine import ManimCEEngine, renderer_capabilities
from app.main import app
from app.render_identity import verify_video
from app.routers.system import probe_renderer_connection, update_renderer_config
from app.schemas import AudioClip, RendererConfigUpdateRequest, RendererConnectionTestRequest
from app.services.audio import build_subtitles, list_tts_capabilities, mux_audio_tracks, probe_audio_file


def _write_sine_wav(path: Path, *, duration_s: float = 1.2, sample_rate: int = 16000, freq_hz: float = 440.0) -> None:
    frame_count = int(duration_s * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for index in range(frame_count):
            sample = int(12000 * math.sin(2.0 * math.pi * freq_hz * index / sample_rate))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))


def _make_project_payload(project_id: str | None = None) -> dict:
    pid = project_id or str(uuid4())
    return {
        "schemaVersion": "1.0.0",
        "id": pid,
        "name": "Audio & GPU Test Scene",
        "graph": {
            "schemaVersion": "1.0.0",
            "nodes": [
                {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1.0}, "position": {"x": 0, "y": 0}},
                {"id": "draw", "componentId": "animation.create", "parameters": {}, "position": {"x": 200, "y": 0}},
            ],
            "edges": [
                {"id": "e1", "source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"},
            ],
        },
        "timeline": [
            {"id": "ev1", "nodeId": "draw", "start": 0.0, "duration": 1.5, "easing": "linear"},
        ],
        "scene": {
            "background": "#101722",
            "quality": "preview",
            "frameRate": 30,
            "frameWidth": 14.222,
            "frameHeight": 8.0,
        },
    }


def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, access_mode: str = "local") -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", access_mode)
    monkeypatch.setenv("MANIM_STUDIO_RENDER_QUEUE", "local")
    monkeypatch.delenv("MANIM_STUDIO_RENDERER_URL", raising=False)
    monkeypatch.delenv("MANIM_STUDIO_RENDERER_TOKEN_FILE", raising=False)
    reset_settings_cache()
    remote_renderer.forget_status()
    dispose_engines()
    monkeypatch.setattr(api_support.render_manager, "artifact_store", create_artifact_store())


@pytest.fixture(autouse=True)
def _clean_runtime_caches():
    yield
    reset_settings_cache()
    remote_renderer.forget_status()
    dispose_engines()


def test_opengl_render_command_and_capabilities() -> None:
    engine = ManimCEEngine()
    cairo_cmd = engine.render_command(Path("scene.py"), Path("out"), "preview", renderer="cairo")
    assert cairo_cmd[cairo_cmd.index("--renderer") + 1] == "cairo"
    assert "--write_to_movie" not in cairo_cmd

    opengl_cmd = engine.render_command(Path("scene.py"), Path("out"), "preview", renderer="opengl")
    assert opengl_cmd[opengl_cmd.index("--renderer") + 1] == "opengl"
    assert "--write_to_movie" in opengl_cmd
    assert "--format" in opengl_cmd
    assert opengl_cmd[opengl_cmd.index("--format") + 1] == "mp4"

    caps = renderer_capabilities()
    for key in ("cairo", "opengl", "nvenc", "gpuName", "colabCli"):
        assert key in caps
    assert caps["cairo"] is True


def test_renderer_runtime_config_local_vs_hosted_and_ssrf(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _isolated_env(monkeypatch, tmp_path, access_mode="local")
    with TestClient(app) as client:
        res = client.get("/api/renderer")
        assert res.status_code == 200
        body = res.json()
        assert body["mode"] == "local"
        assert body["configurable"] is True
        assert body["defaultBackend"] == "cairo"
        assert "backends" in body and body["backends"]["cairo"] is True
        assert "colabCliAvailable" in body

        # Switch default backend to opengl in local mode
        upd = client.put("/api/renderer/config", json={"queueMode": "local", "defaultBackend": "opengl"})
        assert upd.status_code == 200
        assert upd.json()["defaultBackend"] == "opengl"

        # Save a token with a valid private URL while staying in local mode — token must NEVER leak in GET
        secret_token = "local-test-renderer-token-1234567890"
        upd_secret = client.put(
            "/api/renderer/config",
            json={
                "queueMode": "local",
                "defaultBackend": "cairo",
                "url": "http://127.0.0.1:18000",
                "name": "Colab Test",
                "token": secret_token,
            },
        )
        assert upd_secret.status_code == 200
        raw_get = client.get("/api/renderer").text
        assert secret_token not in raw_get
        assert client.get("/api/renderer").json()["remoteConfig"]["hasToken"] is True

        # SSRF guard: non-private public URL must be rejected with 422
        ssrf = client.put(
            "/api/renderer/config",
            json={"queueMode": "remote", "defaultBackend": "opengl", "url": "https://evil.example.com", "token": secret_token},
        )
        assert ssrf.status_code == 422

        ssrf_test = client.post(
            "/api/renderer/test",
            json={"url": "http://169.254.169.254/latest/meta-data", "token": secret_token},
        )
        assert ssrf_test.status_code == 422

    # Hosted mode must refuse PUT /api/renderer/config and POST /api/renderer/test with 403
    _isolated_env(monkeypatch, tmp_path, access_mode="hosted")
    with pytest.raises(HTTPException) as exc_update:
        update_renderer_config(RendererConfigUpdateRequest(queueMode="local", defaultBackend="opengl"))
    assert exc_update.value.status_code == 403

    with pytest.raises(HTTPException) as exc_test:
        probe_renderer_connection(RendererConnectionTestRequest(url="http://127.0.0.1:18000"))
    assert exc_test.value.status_code == 403


def test_subtitles_builder_srt_and_vtt() -> None:
    clips = [
        AudioClip(
            id="c2",
            label="Second",
            kind="voiceover",
            assetId=str(uuid4()),
            start=3.25,
            duration=2.5,
            captionText="Then the basis vectors land on the columns of the matrix.",
        ),
        AudioClip(
            id="c1",
            label="First",
            kind="voiceover",
            assetId=str(uuid4()),
            start=0.5,
            duration=2.0,
            captionText="Watch the unit square.",
        ),
        AudioClip(
            id="c3",
            label="Muted",
            kind="voiceover",
            assetId=str(uuid4()),
            start=6.0,
            duration=1.5,
            muted=True,
            captionText="Should not appear.",
        ),
        AudioClip(
            id="c4",
            label="Music",
            kind="music",
            assetId=str(uuid4()),
            start=0.0,
            duration=10.0,
            captionText=None,
        ),
    ]
    srt = build_subtitles(clips, "srt")
    vtt = build_subtitles(clips, "vtt")
    assert srt is not None and vtt is not None
    assert "00:00:00,500 --> 00:00:02,500" in srt
    assert "00:00:03,250 --> 00:00:05,750" in srt
    assert srt.index("Watch the unit square.") < srt.index("Then the basis vectors")
    assert "Should not appear." not in srt
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:00.500 --> 00:00:02.500" in vtt


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe required")
def test_audio_probe_and_real_ffmpeg_mux_passes_verify_video(tmp_path: Path) -> None:
    wav_path = tmp_path / "tone.wav"
    _write_sine_wav(wav_path, duration_s=1.2)
    probe = probe_audio_file(wav_path)
    assert 1.0 <= probe["duration"] <= 1.4
    assert len(probe["peaks"]) == 48
    assert all(0.0 <= peak <= 1.0 for peak in probe["peaks"])

    video_in = tmp_path / "input.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=30:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video_in),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    video_out = tmp_path / "muxed.mp4"
    clip = AudioClip(
        id="tone-1",
        label="Tone",
        kind="voiceover",
        assetId=str(uuid4()),
        start=0.2,
        duration=1.2,
        volume=0.8,
        fadeIn=0.05,
        fadeOut=0.1,
    )
    mux_audio_tracks(video_in, [(clip, wav_path)], video_out)
    assert video_out.is_file()

    # Check both video & AAC audio streams exist and verify_video() accepts the muxed artifact
    stream_info = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json", str(video_out)],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    streams = json.loads(stream_info.stdout)["streams"]
    codec_types = {s["codec_type"] for s in streams}
    assert "video" in codec_types and "audio" in codec_types
    assert any(s["codec_type"] == "audio" and s["codec_name"] == "aac" for s in streams)

    verification = verify_video(video_out, 30)
    assert verification.width == 320
    assert verification.height == 180
    assert verification.decoded is True
    assert verification.duration >= 1.9


def test_audio_tts_endpoint_probe_and_render_asset_ownership(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _isolated_env(monkeypatch, tmp_path, access_mode="local")
    with TestClient(app) as client:
        caps_res = client.get("/api/audio/capabilities")
        assert caps_res.status_code == 200
        caps = caps_res.json()
        assert "ffmpegAvailable" in caps
        assert "providers" in caps

        project_payload = _make_project_payload()
        create_res = client.post("/api/projects", json=project_payload)
        assert create_res.status_code == 201
        project_id = create_res.json()["id"]

        # Unowned / nonexistent audio asset ID must be rejected with 422 on POST /api/renders
        bad_render = client.post(
            "/api/renders",
            json={
                "projectId": project_id,
                "graph": project_payload["graph"],
                "timeline": project_payload["timeline"],
                "scene": project_payload["scene"],
                "audioTracks": [
                    {
                        "id": "bad-clip",
                        "label": "Foreign Audio",
                        "kind": "voiceover",
                        "assetId": str(uuid4()),
                        "start": 0.0,
                        "trimStart": 0.0,
                        "duration": 1.0,
                        "volume": 1.0,
                        "fadeIn": 0.0,
                        "fadeOut": 0.0,
                        "muted": False,
                    }
                ],
            },
        )
        assert bad_render.status_code == 422

        # Real local TTS synthesis + probe check when a local engine (e.g. Windows SAPI) is available
        local_caps = list_tts_capabilities()["providers"]["local"]
        if local_caps["available"] and shutil.which("ffprobe") is not None:
            tts_res = client.post(
                f"/api/projects/{project_id}/audio/tts",
                json={
                    "text": "Matrix multiplication transforms space linearly.",
                    "label": "Matrix Intro",
                    "start": 0.5,
                    "provider": "local",
                },
            )
            assert tts_res.status_code == 201, tts_res.text
            tts_body = tts_res.json()
            assert tts_body["provider"] == "local"
            assert tts_body["probe"]["duration"] > 0.2
            assert len(tts_body["probe"]["peaks"]) == 48
            assert tts_body["clip"]["captionText"] == "Matrix multiplication transforms space linearly."
            asset_id = tts_body["asset"]["id"]

            probe_res = client.get(f"/api/projects/{project_id}/assets/{asset_id}/probe")
            assert probe_res.status_code == 200
            assert probe_res.json()["duration"] > 0.2

            # Verify runner._materialize_audio_clips reads ProjectRecord.document and hashes the asset
            clip_obj = AudioClip.model_validate(tts_body["clip"])
            mat_dir = tmp_path / "materialized"
            materialized, hashes = api_support.render_manager._runner._materialize_audio_clips(
                project_id, [clip_obj], mat_dir
            )
            assert len(materialized) == 1
            assert materialized[0][1].is_file()
            assert f"audio:{clip_obj.id}" in hashes
