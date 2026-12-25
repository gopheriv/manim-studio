"""Tests for GPU/OpenGL backend selection, live local renderer config, audio TTS/probing, FFmpeg muxing, and subtitles."""
from __future__ import annotations

import hashlib
import io
import json
import math
import shutil
import struct
import subprocess
import wave
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import account_lifecycle, api_support, remote_renderer
from app.account_context import account_id
from app.artifact_storage import S3ArtifactStore, create_artifact_store
from app.config import reset_settings_cache
from app.db import dispose_engines, session_scope
from app.engine import ManimCEEngine, renderer_capabilities
from app.hosted_controls import HostedControls, RateLimit, route_class
from app.http_client import HTTPResponse, HTTPStatusError
from app.main import app
from app.models import AccountRecord, DailyUsageRecord, RenderJobRecord
from app.remote_rendering import RemoteRenderRunner, _Stop
from app.render_identity import (
    ArtifactManifest,
    RenderEnvironment,
    RenderIdentity,
    render_identity,
    verify_video,
)
from app.rendering import RenderManager, _ActiveJob
from app.routers.system import probe_renderer_connection, update_renderer_config
from app.schemas import AudioClip, RendererConfigUpdateRequest, RendererConnectionTestRequest
from app.services import audio
from app.services.audio import (
    AudioServiceError,
    _synthesize_openai,
    build_subtitles,
    list_tts_capabilities,
    mux_audio_tracks,
    probe_audio_file,
    synthesize_speech,
)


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
    assert len(probe_audio_file(wav_path, bars=600)["peaks"]) == 600
    assert len(probe_audio_file(wav_path, bars=9000)["peaks"]) == 600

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

    # A final render must use FFprobe's source duration minus each clip's trim,
    # not the standalone 3-second fallback or the duration of the whole video.
    from app.rendering.finalizer import RenderFinalizer

    inferred = clip.model_copy(update={"duration": None, "trim_start": 0.4, "caption_text": "One"})
    repeated = inferred.model_copy(update={"id": "tone-2", "start": 1.1, "trim_start": 0.7, "caption_text": "Two"})
    from app.services import audio as audio_service

    with patch.object(audio_service, "_probe_duration", wraps=audio_service._probe_duration) as probe_duration:
        result = RenderFinalizer(api_support.render_manager).finalize(
            job_dir=tmp_path, output_path=video_in, clips=[inferred, repeated],
            materialized=[(inferred, wav_path), (repeated, wav_path)], timeout=30, verify_timeout=30)
    assert sum(call.kwargs.get("label") == "audio" for call in probe_duration.call_args_list) == 1
    assert result.mux is not None and result.mux.audio_end == pytest.approx(1.6)
    for fmt, sep in [("srt", ","), ("vtt", ".")]:
        output = result.subtitles[fmt].read_text(encoding="utf-8")
        assert f"00:00:00{sep}200 --> 00:00:01{sep}000" in output
        assert f"00:00:01{sep}100 --> 00:00:01{sep}600" in output


def test_caption_duration_fallback_explicit_short_and_trimmed_away():
    inferred = AudioClip(label="Narration", assetId="source", id="a", start=1, trimStart=4, captionText="Measured")
    explicit = inferred.model_copy(update={"id": "b", "start": 2, "duration": 0.5, "caption_text": "Explicit"})
    assert "00:00:01,000 --> 00:00:04,000" in build_subtitles([inferred], "srt")
    result = build_subtitles([inferred, explicit], "srt", source_seconds={"source": 4.1})
    assert "00:00:01,000 --> 00:00:01,100" in result and "00:00:02,000 --> 00:00:02,500" in result
    empty = build_subtitles([inferred, explicit], "srt", source_seconds={"source": 4})
    assert "Measured" not in empty and empty.startswith("1\n00:00:02,000")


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
            assert len(probe_res.json()["peaks"]) == 48
            probe_url = f"/api/projects/{project_id}/assets/{asset_id}/probe"
            assert len(client.get(probe_url, params={"bars": 600}).json()["peaks"]) == 600
            assert client.get(probe_url, params={"bars": 601}).status_code == 422

            # Verify runner._materialize_audio_clips reads ProjectRecord.document and hashes the asset
            clip_obj = AudioClip.model_validate(tts_body["clip"])
            repeat = clip_obj.model_copy(update={"id": "repeat", "start": clip_obj.start + 2.0})
            mat_dir = tmp_path / "materialized"
            materialized, hashes = api_support.render_manager._runner._materialize_audio_clips(
                project_id, [clip_obj, repeat], mat_dir
            )
            assert [clip for clip, _ in materialized] == [clip_obj, repeat]
            target = materialized[0][1]
            assert materialized[1][1] == target
            assert list(mat_dir.iterdir()) == [target]
            assert target.is_file()
            assert hashes[f"audio:{clip_obj.id}"] != hashes[f"audio:{repeat.id}"]


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def upload_file(self, filename: str, bucket: str, key: str, ExtraArgs: dict | None = None) -> None:  # noqa: N803
        self.objects[(bucket, key)] = Path(filename).read_bytes()

    def get_object(self, Bucket: str, Key: str) -> dict[str, object]:  # noqa: N803
        if (Bucket, Key) not in self.objects:
            raise KeyError((Bucket, Key))
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop((Bucket, Key), None)


def test_tts_auto_prefers_local_and_openai_quota_reserve_release(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolated_env(monkeypatch, tmp_path, access_mode="local")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-tts-key")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_BILLING_MODEL", "gpt-4o-mini-tts")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION", "0.60")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION", "12.00")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "5")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY", "100000")
    reset_settings_cache()

    # Local-first "auto" policy: defaultProvider is "local" when both local and OpenAI are available.
    with patch("app.services.audio._windows_sapi_voices", return_value=("TestVoice",)), \
            patch("app.services.audio._linux_tts_binary", return_value="/usr/bin/espeak-ng"):
        caps = list_tts_capabilities()
        assert caps["defaultProvider"] == "local"
        assert caps["providers"]["openai"]["available"] is True
        assert caps["providers"]["local"]["available"] is True

        def fake_local(text: str, *, voice: str | None, speed: float, dest_dir: Path):
            out = dest_dir / "voiceover.wav"
            _write_sine_wav(out, duration_s=0.5)
            return out, "audio/wav", "local"

        with patch("app.services.audio._synthesize_local", side_effect=fake_local):
            _, _, chosen = synthesize_speech("Hello world", provider="auto", dest_dir=tmp_path)
            assert chosen == "local"

    with patch("app.services.audio._windows_sapi_voices", return_value=()), \
            patch("app.services.audio._linux_tts_binary", return_value=None), \
            patch("app.services.audio.request_bytes", return_value=HTTPResponse(200, b"ID3fixture", {})):
        assert list_tts_capabilities()["defaultProvider"] == "openai"
        assert synthesize_speech("Local workspace fallback.", provider="auto", dest_dir=tmp_path)[2] == "openai"

    # Preserve the adapter's quota contract in isolation. Hosted routes may not call this adapter.
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    owner = str(uuid4())
    now = datetime.now(UTC)
    with session_scope() as session:
        session.add(AccountRecord(id=owner, username="tts-user", password_hash="x", created_at=now))

    token = account_id.set(owner)
    try:
        with patch("app.services.audio._windows_sapi_voices", return_value=()), \
                patch("app.services.audio._linux_tts_binary", return_value=None):
            # 1. Successful OpenAI TTS call reserves and keeps quota (no TypeError!).
            with patch("app.services.audio.request_bytes", return_value=HTTPResponse(200, b"ID3fake-mp3-data", {})):
                path, media_type, chosen = _synthesize_openai("Linear maps preserve lines.", voice=None, speed=1.0, dest_dir=tmp_path)
            assert chosen == "openai" and media_type == "audio/mpeg" and path.is_file()
            with session_scope() as session:
                usage = session.get(DailyUsageRecord, (owner, now.date()))
                assert usage is not None
                assert usage.ai_calls == 1
                assert usage.reserved_microusd > 0
                spent_after_first = usage.reserved_microusd

            # 2. Failed OpenAI HTTP request releases the reservation back cleanly.
            with patch("app.services.audio.request_bytes", side_effect=HTTPStatusError(502, b"bad gateway")), \
                    pytest.raises(AudioServiceError, match="OpenAI TTS request failed"):
                _synthesize_openai("Will fail.", voice=None, speed=1.0, dest_dir=tmp_path)
            with session_scope() as session:
                usage = session.get(DailyUsageRecord, (owner, now.date()))
                assert usage is not None
                assert usage.ai_calls == 1
                assert usage.reserved_microusd == spent_after_first

            # 3. Exhausted budget returns 429 QuotaExceededError (HTTPException), never swallowed.
            monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "1")
            with pytest.raises(HTTPException) as exc_quota:
                _synthesize_openai("Over daily limit.", voice=None, speed=1.0, dest_dir=tmp_path)
            assert exc_quota.value.status_code == 429

            # 4. Mismatched billing model returns 503 ServiceUnavailableError.
            monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY", "5")
            monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_BILLING_MODEL", "gpt-5-other")
            with pytest.raises(HTTPException) as exc_model:
                _synthesize_openai("Wrong billing model.", voice=None, speed=1.0, dest_dir=tmp_path)
            assert exc_model.value.status_code == 503
    finally:
        account_id.reset(token)


def test_hosted_audio_rate_limits_classify_tts_and_probe() -> None:
    assert route_class("POST", "/api/projects/p1/audio/tts") == "ai"
    assert route_class("GET", "/api/projects/p1/assets/a1/probe") == "render"
    assert route_class("GET", "/api/projects/p1/assets/a1") is None

    mini = FastAPI()

    @mini.post("/api/projects/{project_id}/audio/tts")
    def fake_tts(project_id: str) -> dict[str, str]:
        return {"ok": project_id}

    @mini.get("/api/projects/{project_id}/assets/{asset_id}/probe")
    def fake_probe(project_id: str, asset_id: str) -> dict[str, str]:
        return {"ok": asset_id}

    clock = [0.0]
    mini.add_middleware(
        HostedControls,
        rate_limits={"ai": RateLimit(1, 60.0), "render": RateLimit(1, 60.0)},
        clock=lambda: clock[0],
    )
    client = TestClient(mini)
    assert client.post("/api/projects/p1/audio/tts").status_code == 200
    tts_limited = client.post("/api/projects/p1/audio/tts")
    assert tts_limited.status_code == 429
    assert "retry-after" in tts_limited.headers

    assert client.get("/api/projects/p1/assets/a1/probe").status_code == 200
    probe_limited = client.get("/api/projects/p1/assets/a1/probe")
    assert probe_limited.status_code == 429
    assert "retry-after" in probe_limited.headers


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe required")
def test_mux_audio_longer_than_video_holds_last_frame_without_truncation(tmp_path: Path) -> None:
    video_in = tmp_path / "short.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video_in),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    wav_long = tmp_path / "long-narration.wav"
    _write_sine_wav(wav_long, duration_s=2.2)

    out_extended = tmp_path / "extended.mp4"
    long_clip = AudioClip(
        id="long-1",
        label="Long Narration",
        kind="voiceover",
        assetId=str(uuid4()),
        start=0.2,
        duration=2.2,
        volume=1.0,
    )
    mux_ext = mux_audio_tracks(video_in, [(long_clip, wav_long)], out_extended)
    assert mux_ext.extended is True
    assert mux_ext.held_seconds >= 1.3
    verified_ext = verify_video(out_extended, 30)
    assert verified_ext.decoded is True
    assert verified_ext.width == 320 and verified_ext.height == 180
    assert verified_ext.duration >= 2.3

    assert mux_ext.encoder == "libx264"

    # The graphics card encodes when it can. When it refuses the video, libx264 finishes the same job.
    if renderer_capabilities()["nvenc"]:
        mux_card = mux_audio_tracks(video_in, [(long_clip, wav_long)], tmp_path / "card.mp4", encoder="h264_nvenc")
        assert mux_card.encoder == "h264_nvenc" and verify_video(tmp_path / "card.mp4", 30).duration >= 2.3
    with patch.dict(audio._ENCODERS, {"h264_nvenc": ["-preset", "not-a-preset"]}):
        refused = mux_audio_tracks(video_in, [(long_clip, wav_long)], tmp_path / "refused.mp4", encoder="h264_nvenc")
    assert refused.encoder == "libx264" and verify_video(tmp_path / "refused.mp4", 30).duration >= 2.3

    # Shorter audio keeps fast video stream copy without extending duration.
    wav_short = tmp_path / "short-narration.wav"
    _write_sine_wav(wav_short, duration_s=0.4)
    out_copied = tmp_path / "copied.mp4"
    short_clip = AudioClip(
        id="short-1", label="Short", kind="voiceover", assetId=str(uuid4()), start=0.1, duration=0.4
    )
    mux_copy = mux_audio_tracks(video_in, [(short_clip, wav_short)], out_copied)
    assert mux_copy.extended is False
    assert mux_copy.held_seconds == 0.0
    assert verify_video(out_copied, 30).duration < 1.2


def test_startup_remote_queue_hydration_and_job_target_pinning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolated_env(monkeypatch, tmp_path, access_mode="local")
    secret_token = "hydrated-remote-token-0123456789abcdef"
    remote_renderer.save_runtime_override(
        queue_mode="remote",
        default_backend="opengl",
        url="http://127.0.0.1:18000",
        name="Colab GPU",
        token=secret_token,
    )

    # Fresh RenderManager hydrates persisted remote queue mode on startup.
    hydrated = RenderManager()
    try:
        assert hydrated.queue_mode == "remote"
        assert hydrated.remote is not None
        assert hydrated.max_workers >= 4
        assert remote_renderer.resolve_renderer_config().default_backend == "opengl"
    finally:
        hydrated.shutdown(wait=True)

    # Explicit celery/worker queue modes ignore local runtime overrides.
    monkeypatch.setenv("MANIM_STUDIO_RENDER_QUEUE", "celery")
    reset_settings_cache()
    assert remote_renderer.resolve_queue_mode() == "celery"
    assert remote_renderer.local_renderer_configurable() is False
    celery_mgr = RenderManager()
    assert celery_mgr.queue_mode == "celery"
    assert celery_mgr.remote is None

    # Switching local -> remote resizes executor; switching remote -> local still routes remote-pinned jobs remotely.
    monkeypatch.setenv("MANIM_STUDIO_RENDER_QUEUE", "local")
    reset_settings_cache()
    live_mgr = RenderManager(queue_mode="local", max_workers=1)
    try:
        live_mgr.reconfigure_queue_mode("remote")
        assert live_mgr.queue_mode == "remote"
        assert live_mgr.max_workers >= 4
        assert live_mgr.remote is not None

        job_id = str(uuid4())
        job_dir = live_mgr._job_dir(job_id)
        job_dir.mkdir(parents=True)
        (job_dir / "scene.py").write_text("from manim import Scene\nclass Main(Scene):\n    def construct(self): pass\n", encoding="utf-8")
        now = datetime.now(UTC)
        with session_scope() as session:
            session.add(
                RenderJobRecord(
                    id=job_id,
                    status="queued",
                    quality="preview",
                    created_at=now,
                    updated_at=now,
                    request_data={"executionTarget": "remote"},
                    cancel_requested=False,
                    logs_path=str(job_dir / "render.log"),
                )
            )
        # Switch live manager back to local BEFORE the pinned remote job runs.
        live_mgr.reconfigure_queue_mode("local")
        assert live_mgr.queue_mode == "local"
        seen_remote: list[str] = []
        with patch.object(live_mgr.remote, "run", side_effect=lambda jid, _act: seen_remote.append(jid)):
            live_mgr._execute(job_id, _ActiveJob())
        assert seen_remote == [job_id]
    finally:
        live_mgr.shutdown(wait=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe required")
def test_remote_finalizer_audio_subtitles_artifact_store_gdpr_and_delete(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolated_env(monkeypatch, tmp_path, access_mode="local")
    fake_s3 = _FakeS3Client()
    s3_store = S3ArtifactStore("studio-bucket", fake_s3, prefix="env")
    manager = RenderManager(queue_mode="remote", artifact_store=s3_store)
    monkeypatch.setattr(api_support, "render_manager", manager)

    owner = str(uuid4())
    now = datetime.now(UTC)
    project_payload = _make_project_payload()
    project_id = project_payload["id"]

    # Create a real silent MP4 as what the remote renderer returns, plus a longer WAV audio asset owned by the project.
    remote_mp4 = tmp_path / "remote-silent.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(remote_mp4),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    remote_verification = verify_video(remote_mp4, 30)

    wav_src = tmp_path / "narration.wav"
    _write_sine_wav(wav_src, duration_s=1.6)
    asset_id = str(uuid4())
    asset_loc = s3_store.persist_file(wav_src, f"projects/{project_id}/assets/{asset_id}/narration.wav", "audio/wav")

    try:
        with session_scope() as session:
            session.add(AccountRecord(id=owner, username="audio-remote-user", password_hash="x", created_at=now))
        from app.models import ProjectRecord

        project_payload["assets"] = [
            {
                "id": asset_id,
                "name": "narration.wav",
                "mediaType": "audio/wav",
                "location": asset_loc,
                "sizeBytes": wav_src.stat().st_size,
            }
        ]
        with session_scope() as session:
            session.add(
                ProjectRecord(
                    id=project_id,
                    name="Remote Audio Project",
                    schema_version="1.0.0",
                    document=project_payload,
                    created_at=now,
                    updated_at=now,
                )
            )

        job_id = str(uuid4())
        job_dir = manager._job_dir(job_id)
        job_dir.mkdir(parents=True)
        code = "from manim import Scene\nclass Main(Scene):\n    def construct(self): pass\n"
        (job_dir / "scene.py").write_text(code, encoding="utf-8")
        (job_dir / "render.log").write_text("Queued.\n", encoding="utf-8")
        profile = {"quality": "preview", "pixelWidth": 320, "pixelHeight": 180, "frameRate": 30}
        clip = AudioClip(
            id="vo-1",
            label="Voiceover",
            kind="voiceover",
            assetId=asset_id,
            start=0.2,
            duration=1.6,
            captionText="Watch the narration extend the final frame cleanly.",
        )
        remote_manifest = ArtifactManifest(
            jobId="rem-job-1",
            projectId=project_id,
            identity=RenderIdentity(
                irDigest="d" * 64,
                sourceHash=hashlib.sha256(code.encode("utf-8")).hexdigest(),
                compilerVersion="cmp-v1",
                renderProfile=profile,
                environment=RenderEnvironment(
                    fingerprint="e" * 64,
                    engineVersion="0.21.0",
                    dependencies={"renderer": "cairo"},
                    resources={},
                    cacheable=True,
                    findings=[],
                ),
            ),
            startedAt=now,
            completedAt=now,
            artifact="/remote/output.mp4",
            verification=remote_verification,
            environmentStable=True,
        )

        with session_scope() as session:
            session.add(
                RenderJobRecord(
                    id=job_id,
                    project_id=project_id,
                    status="running",
                    quality="preview",
                    created_at=now,
                    updated_at=now,
                    request_data={
                        "projectId": project_id,
                        "irDigest": "d" * 64,
                        "compilerVersion": "cmp-v1",
                        "renderProfile": profile,
                        "remoteJobId": "rem-job-1",
                        "executionTarget": "remote",
                        "audioTracks": [clip.model_dump(mode="json", by_alias=True)],
                    },
                    cancel_requested=False,
                    logs_path=str(job_dir / "render.log"),
                )
            )

        class _FakeRemoteClient:
            name = "colab-gpu"
            config = type("Cfg", (), {"host": "127.0.0.1:18000"})()

            def manifest(self, rid: str) -> dict:
                return remote_manifest.model_dump(mode="json", by_alias=True)

            def download(self, rid: str, dest: Path, expected_size: int) -> tuple[str, int]:
                data = remote_mp4.read_bytes()
                dest.write_bytes(data)
                return hashlib.sha256(data).hexdigest(), len(data)

            def logs(self, rid: str) -> str:
                return "Remote ManimCE render finished.\n"

            def delete(self, rid: str) -> None:
                return None

        runner = RemoteRenderRunner(manager, client_factory=_FakeRemoteClient)
        with pytest.raises(_Stop):
            runner._collect(job_id, _FakeRemoteClient(), "rem-job-1", _ActiveJob())

        completed = manager.get(job_id)
        assert completed is not None
        assert completed.status == "succeeded"
        assert completed.has_audio is True
        assert completed.has_subtitles is True

        # Manifest reflects audio provenance + extended muxed video duration (>= 1.7s, not truncated at 1.0s).
        saved_manifest = manager.manifest(job_id)
        assert saved_manifest is not None
        assert f"audio:{clip.id}" in saved_manifest.identity.asset_hashes
        assert saved_manifest.verification.duration >= 1.7

        # Subtitles are persisted in S3 ArtifactStore and served even if local job_dir copies are removed.
        srt_loc = manager.subtitle_location(job_id, "srt")
        vtt_loc = manager.subtitle_location(job_id, "vtt")
        assert srt_loc is not None and srt_loc.startswith("s3://studio-bucket/")
        assert vtt_loc is not None and vtt_loc.startswith("s3://studio-bucket/")
        (job_dir / "subtitles.srt").unlink(missing_ok=True)
        (job_dir / "subtitles.vtt").unlink(missing_ok=True)
        assert "Watch the narration extend" in s3_store.read_text(vtt_loc)

        # Subtitle HTTP route streams directly from ArtifactStore.
        from app.routers.renders import render_subtitles

        vtt_resp = render_subtitles(job_id, "vtt")
        assert vtt_resp.media_type == "text/vtt; charset=utf-8"

        # Existing audio artifacts from a migrated trusted workspace remain downloadable,
        # exportable and deletable in hosted mode; this must not decode the audio again.
        from app.manage_accounts import assign_legacy

        assert assign_legacy("audio-remote-user")["render_jobs"] == 1
        monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
        token = account_id.set(owner)
        try:
            # GDPR account export includes stored subtitles.srt and subtitles.vtt from ArtifactStore.
            export_zip = account_lifecycle.export_account(owner)
            try:
                with zipfile.ZipFile(export_zip) as archive:
                    names = set(archive.namelist())
                    assert f"renders/{job_id}/subtitles.srt" in names
                    assert f"renders/{job_id}/subtitles.vtt" in names
                    assert "Watch the narration extend" in archive.read(f"renders/{job_id}/subtitles.vtt").decode("utf-8")
            finally:
                export_zip.unlink(missing_ok=True)

            # Deleting the render cleans up subtitles from S3 ArtifactStore too.
            assert manager.delete(job_id) is True
            assert ("studio-bucket", f"env/renders/{job_id}/subtitles.srt") not in fake_s3.objects
            assert ("studio-bucket", f"env/renders/{job_id}/subtitles.vtt") not in fake_s3.objects
        finally:
            account_id.reset(token)
    finally:
        manager.shutdown(wait=True)


def test_preview_frame_honors_renderer_backend_and_rejects_opengl_in_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolated_env(monkeypatch, tmp_path, access_mode="local")
    code = "from manim import Scene\nclass Main(Scene):\n    def construct(self): pass\n"
    cairo_id = render_identity(code, renderer="cairo")
    opengl_id = render_identity(code, renderer="opengl")
    assert cairo_id.cache_key() != opengl_id.cache_key()

    payload = _make_project_payload()
    seen_backends: list[str] = []

    def fake_preview(code_str, t, *, renderer_backend="cairo", **kwargs):
        seen_backends.append(renderer_backend)
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, 12

    with TestClient(app) as client:
        # The test computer may have no graphics card at all.
        with (patch.object(api_support.render_manager, "preview_frame", side_effect=fake_preview),
              patch("app.rendering.preflight.target_capabilities", return_value={"opengl": True, "tex": True})):
            res = client.post(
                "/api/graphs/preview-frame",
                json={
                    "graph": payload["graph"],
                    "timeline": payload["timeline"],
                    "scene": payload["scene"],
                    "time": 0.5,
                    "rendererBackend": "opengl",
                },
            )
            assert res.status_code == 200
            assert seen_backends == ["opengl"]

        # Inside a CPU container sandbox, OpenGL previews must be explicitly rejected (422), never silently Cairo.
        with patch("app.routers.graphs.sandbox_required", return_value=True):
            rejected = client.post(
                "/api/graphs/preview-frame",
                json={
                    "graph": payload["graph"],
                    "timeline": payload["timeline"],
                    "scene": payload["scene"],
                    "time": 0.5,
                    "rendererBackend": "opengl",
                },
            )
            assert rejected.status_code == 422
            assert "OpenGL" in rejected.json()["detail"]
