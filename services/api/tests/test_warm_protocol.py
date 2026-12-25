"""Typed warm-worker job transport and a real single-use Cairo render."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import time

import pytest

from app.engine import ManimCEEngine
from app.render_identity import capture_environment, renderer_environment
from app.rendering.warm_pool import WarmPool, _import_key
from app.warm_native import APP, WarmJob, config_override


def test_only_known_native_commands_are_reconstructed(tmp_path):
    media = tmp_path / "media-1"
    command = ManimCEEngine().render_command(tmp_path / "scene.py", media, "preview")
    sha = "a" * 64
    job = WarmJob.for_command(tmp_path, media, command, sha, "preview")
    assert job and job == WarmJob.decode(job.wire())
    assert job.command(tmp_path / "scene.py") == command
    assert not WarmJob.for_command(tmp_path, media, [*command, "-p"], sha, "preview")
    assert not WarmJob.for_command(tmp_path, media, command, sha, "render")
    assert not WarmJob.for_command(tmp_path, media, command, "not a hash", "preview")
    capture = [sys.executable, str(APP / "native_label_capture.py"), str(media / "encoding.started"),
               str(media / "label-plan.json"), *command[3:-2], "--disable_caching", *command[-2:]]
    assert WarmJob.for_command(tmp_path, media, capture, sha, "render")
    keeping = [part for part in capture if part != "--disable_caching"]  # Unchanged animations are used again.
    kept = WarmJob.for_command(tmp_path, media, keeping, sha, "render")
    assert kept and kept.labels and kept.command(tmp_path / "scene.py") == keeping
    assert not WarmJob.for_command(tmp_path, media, capture, sha, "preview")
    with pytest.raises(ValueError):
        WarmJob.decode(b"{}")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="native fixture requires FFmpeg")
def test_ready_worker_renders_verified_scene_once(tmp_path, monkeypatch):
    from app.rendering.warm_pool import warm_enabled

    monkeypatch.setenv("MANIM_STUDIO_WARM_RENDERER", "1")
    if not warm_enabled("local"):
        pytest.skip("native standby intentionally disabled for this execution context")
    if config_override(tmp_path):
        pytest.skip("site or user Manim configuration is intentionally excluded from warm rendering")
    environment = capture_environment("")
    key = _import_key(environment)
    if key is None:
        pytest.skip("test needs the pinned native renderer")
    directory = tmp_path / "scene-job"
    directory.mkdir()
    source = directory / "scene.py"
    code = ("from manim import *\nclass GeneratedScene(Scene):\n"
            "    def construct(self):\n        self.add(Dot())\n        self.wait(0.2)\n")
    source.write_text(code, encoding="utf-8")
    media = directory / "media-1"
    media.mkdir()
    native = ManimCEEngine().render_command(source, media, "preview")
    command = [sys.executable, str(APP / "native_label_capture.py"), str(media / "encoding.started"), "", *native[3:]]
    job = WarmJob.for_command(directory, media, command, hashlib.sha256(code.encode()).hexdigest(), "render")
    assert job
    pool = WarmPool()
    process = None
    try:
        pool.prime(key, renderer_environment())
        deadline = time.monotonic() + 40
        while not pool.ready and time.monotonic() < deadline:
            time.sleep(.04)
        assert pool.ready
        process = pool.take(key, job, kind="render")
        assert process is not None
        assert pool.take(key, job, kind="render") is None
        assert process.wait(timeout=45) == 0, (directory / "render.log").read_text(encoding="utf8")
        video, = [p for p in media.rglob("GeneratedScene.mp4") if "partial_movie_files" not in p.parts]
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "null", "-"], check=True, timeout=15)
        assert (media / "encoding.started").is_file()
    finally:
        if process and process.stdin:
            process.stdin.close()
            process.wait(timeout=12)
        pool.close()
