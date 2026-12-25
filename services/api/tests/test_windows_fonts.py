"""Text scenes stay cacheable on Windows, where the fonts come from the registry and not from Fontconfig."""
from __future__ import annotations

import os
import shutil
import subprocess
from unittest.mock import patch

import pytest

from app import render_identity as identity
from app.rendering import RenderManager
from app.rendering import preview as preview_module

TEXT_SCENE = 'from manim import *\nclass GeneratedScene(Scene):\n    def construct(self):\n        self.add(Text("Hi"))\n'
on_windows = pytest.mark.skipif(os.name != "nt", reason="Windows font registry")
needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg and ffprobe required")
FONTS, SUBSTITUTES, LINKS = identity._WINDOWS_FONT_KEYS


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A made-up Windows: a font folder, a personal font folder that does not exist yet, and a registry."""
    fonts, elsewhere = tmp_path / "Windows" / "Fonts", tmp_path / "App"
    fonts.mkdir(parents=True)
    elsewhere.mkdir()
    (tmp_path / "Local").mkdir()
    (fonts / "arial.ttf").write_bytes(b"arial")
    (elsewhere / "brand.otf").write_bytes(b"brand")
    registry = {rf"HKLM\{FONTS}": [["Arial (TrueType)", "arial.ttf"]], rf"HKLM\{SUBSTITUTES}": [["Helv", "Arial"]],
                rf"HKLM\{LINKS}": [["Arial", ["msgothic.ttc,MS Gothic"]]],
                rf"HKCU\{FONTS}": [["Brand (OpenType)", str(elsewhere / "brand.otf")]]}
    monkeypatch.setattr(identity, "_windows_font_registry", lambda: registry)
    environment = {"WINDIR": str(tmp_path / "Windows"), "LOCALAPPDATA": str(tmp_path / "Local")}
    return tmp_path, registry, lambda: identity._windows_font_resources(environment)


def test_font_fingerprint_is_stable_and_follows_every_input(machine):
    root, registry, fingerprint = machine
    first = fingerprint()
    assert fingerprint() == first
    assert set(first) == {"fonts", "fontRegistry", "fontFiles", "userFonts"}
    # The same length and name, other contents.
    (root / "Windows/Fonts/arial.ttf").write_bytes(b"ARIAL")
    edited = fingerprint()
    assert edited["fonts"] != first["fonts"] and edited["fontFiles"] == first["fontFiles"]
    (root / "App/brand.otf").write_bytes(b"BRAND")
    assert fingerprint()["fontFiles"] != first["fontFiles"]
    personal = root / "Local/Microsoft/Windows/Fonts"
    personal.mkdir(parents=True)
    (personal / "mine.ttf").write_bytes(b"mine")
    assert fingerprint()["userFonts"] != first["userFonts"]
    registry[rf"HKLM\{LINKS}"][0][1].append("segoeui.ttf")
    assert fingerprint()["fontRegistry"] != first["fontRegistry"]


def test_files_that_are_not_fonts_do_not_invalidate_text_scenes(machine):
    root, _, fingerprint = machine
    first = fingerprint()
    (root / "Windows/Fonts/desktop.ini").write_text("[view]")
    assert fingerprint() == first


def test_an_empty_font_registry_is_not_cacheable(machine):
    _, registry, fingerprint = machine
    registry.clear()
    with pytest.raises(ValueError, match="empty"):
        fingerprint()


@on_windows
@needs_ffmpeg
def test_text_scenes_are_cacheable_on_this_windows_installation():
    path = os.environ["PATH"]
    first = identity.capture_environment(TEXT_SCENE)
    assert first.findings == []
    assert first.cacheable
    assert {"fonts", "fontRegistry", "userFonts"} <= set(first.resources)
    assert first.dependencies["pango"].count(".") == 2
    # Reading the text libraries' versions must not change this process, or the next capture would differ.
    assert os.environ["PATH"] == path
    assert identity.capture_environment(TEXT_SCENE) == first
    # Fonts chosen at run time are covered too, because every installed font is fingerprinted.
    assert identity.capture_environment(TEXT_SCENE.replace('Text("Hi")', 'Text("Hi", font=name)')).cacheable


@on_windows
@needs_ffmpeg
def test_repeated_text_previews_reuse_the_verified_video_and_frame(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    renders, lookups = [], []

    def render(_code, video, _entry, **_options):
        renders.append(video)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=15:duration=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)], check=True, timeout=30)

    original = preview_module.record_telemetry
    monkeypatch.setattr(preview_module, "record_telemetry", lambda name, **fields: (
        lookups.append(fields["hit"]) if name == "preview_cache" else None, original(name, **fields))[1])
    manager = RenderManager(queue_mode="worker")
    manager._render_preview_video = render
    with patch("app.rendering.preview_frames._decode", wraps=preview_module.VerifiedPreviewFrames.extract.__globals__["_decode"]) as decode:
        images = [manager.preview_frame(TEXT_SCENE, .5, profile={"frameRate": 15})[0] for _ in range(3)]
    assert lookups == [False, True, True]
    assert len(renders) == 1
    assert decode.call_count == 1  # The second and third request got the frame that was already decoded.
    assert images[0] == images[1] == images[2]
