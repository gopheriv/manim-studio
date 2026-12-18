"""Pixel, timing, provenance and memory contracts for verified native preview extraction."""
from __future__ import annotations

import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from app.render_identity import VideoVerification, verify_video
from app.rendering import RenderManager
from app.rendering import preview_frames as frames

TOOLS = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not TOOLS, reason="FFmpeg and ffprobe required for video fixtures")


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *args], capture_output=True, check=True, timeout=30)


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, VideoVerification]:
    path = tmp_path_factory.mktemp("native-preview") / "scene.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=2", "-c:v", "libx264", "-threads", "1",
            "-g", "6", "-keyint_min", "6", "-sc_threshold", "0", "-pix_fmt", "yuv420p", str(path))
    return path, verify_video(path, 30)


def _pixels(png: bytes) -> tuple[tuple[int, int], bytes]:
    with Image.open(BytesIO(png)) as decoded:
        return decoded.size, decoded.convert("RGB").tobytes()


@needs_ffmpeg
def test_native_png_matches_ffmpeg_pixels_at_keyframes_subframes_and_eof(clip):
    video, verified = clip
    manager = RenderManager(queue_mode="worker")
    cache = frames.VerifiedPreviewFrames()
    for at in [0, .01, 5/12, .5, .51, 7/12, 1.499999, 1.5, 1.51, 1.99, 2, 10]:
        got = cache.extract(video.parent, video, verified, at, isolated=False, frame_rate=12, timeout=30,
                            fallback=Mock(side_effect=AssertionError("expected verified native decode")))
        reference = manager._extract_preview_frame(video, at, frame_rate=12)
        assert _pixels(got) == _pixels(reference), at


@needs_ffmpeg
def test_two_subframe_requests_reuse_the_same_proven_frame(clip):
    video, verified = clip
    cache = frames.VerifiedPreviewFrames()
    with patch.object(frames, "_decode", wraps=frames._decode) as decode:
        kwargs = dict(isolated=False, frame_rate=12, timeout=30, fallback=Mock(side_effect=AssertionError("unexpected fallback")))
        first = cache.extract(video.parent, video, verified, .51, **kwargs)
        assert cache.extract(video.parent, video, verified, .53, **kwargs) is first
        assert decode.call_count == 1


@needs_ffmpeg
def test_unverified_path_uses_subprocess_even_when_pyav_is_installed(clip):
    video, _ = clip
    with patch.object(frames, "_decode", side_effect=AssertionError("unverified native decode")):
        png = RenderManager(queue_mode="worker")._extract_preview_frame(video, .5, frame_rate=12)
        assert _pixels(png)[0] == (160, 90)


@needs_ffmpeg
def test_rotated_video_preserves_ffmpeg_display_transform(clip, tmp_path):
    source, _ = clip
    rotated = tmp_path / "rotated.mp4"
    # Modern FFmpeg uses the input display transform; older versions use the metadata spelling.
    try:
        _ffmpeg("-display_rotation", "90", "-i", str(source), "-c", "copy", str(rotated))
    except subprocess.CalledProcessError:
        _ffmpeg("-y", "-i", str(source), "-c", "copy", "-metadata:s:v:0", "rotate=90", str(rotated))
    verified = verify_video(rotated, 30)
    manager = RenderManager(queue_mode="worker")
    fallback = Mock(wraps=manager._extract_preview_frame)
    result = frames.VerifiedPreviewFrames().extract(tmp_path, rotated, verified, .5, isolated=False, frame_rate=12,
                                                     timeout=30, fallback=fallback)
    assert fallback.call_count == 1
    assert _pixels(result)[0] == (90, 160)
    assert _pixels(result) == _pixels(manager._extract_preview_frame(rotated, .5, frame_rate=12))


class _SideDataType(Enum):
    SEI_UNREGISTERED = 1
    DISPLAYMATRIX = 2


@pytest.mark.parametrize("wrap", [False, True], ids=["enum-keys", "side-data-records"])
def test_native_side_data_allowlist_handles_records_and_mapping_keys(wrap):
    def entry(kind):
        return SimpleNamespace(type=kind) if wrap else kind

    allowed = entry(_SideDataType.SEI_UNREGISTERED)
    denied = entry(_SideDataType.DISPLAYMATRIX)
    assert frames._preview_safe_side_data(())
    assert frames._preview_safe_side_data([allowed])
    assert not frames._preview_safe_side_data([allowed, denied])
    assert not frames._preview_safe_side_data([SimpleNamespace(name="SEI_UNREGISTERED")])
    assert not frames._preview_safe_side_data([SimpleNamespace(type="SEI_UNREGISTERED")])


def _proof(sha: str = "a") -> VideoVerification:
    return VideoVerification(sha256=sha * 64, sizeBytes=100, codec="h264", width=100, height=100,
                             frameRate="12/1", averageFrameRate="12/1", duration=1)


def test_account_content_render_key_and_sandbox_scope_are_isolated(tmp_path):
    cache = frames.VerifiedPreviewFrames()
    parent = tmp_path / "previews"
    fallback = Mock(side_effect=(b"alice", b"bob", b"changed", b"other", b"local"))
    def get(entry, proof, isolated=True):
        return cache.extract(entry, entry / "video.mp4", proof, .5, isolated=isolated, frame_rate=12,
                             timeout=1, fallback=fallback)
    alice, bob, other = parent / "alice/scene", parent / "bob/scene", parent / "alice/other"
    with patch.object(frames, "_decode", side_effect=AssertionError("required sandbox must never use the in-process decoder")):
        assert get(alice, _proof()) == get(alice, _proof()) == b"alice"
        assert get(bob, _proof()) == b"bob"
        assert get(alice, _proof("b")) == b"changed"
        assert get(other, _proof()) == b"other"
    with patch.object(frames, "av", None):
        assert get(alice, _proof(), isolated=False) == b"local"
        assert get(alice, _proof()) == b"alice"
    assert fallback.call_count == 5


def test_lru_limits_both_png_bytes_and_entry_count(tmp_path):
    cache = frames.VerifiedPreviewFrames(max_entries=2, max_bytes=6)
    fallback = Mock(side_effect=(b"aa", b"bb", b"cc", b"aaaaa", b"bb", b"oversize", b"oversize"))
    def get(i: int):
        return cache.extract(tmp_path, tmp_path / "x", _proof(), i/12, isolated=True, frame_rate=12, timeout=1, fallback=fallback)
    assert get(0) == b"aa"
    assert get(1) == b"bb"
    assert get(2) == b"cc"
    assert get(0) == b"aaaaa"  # Count limit evicted 0; five bytes then evicts both old PNGs.
    assert get(1) == b"bb"
    assert get(3) == get(3) == b"oversize"  # A single too-large result is never retained.
    assert fallback.call_count == 7


@pytest.mark.parametrize("metadata", [{"codec": "hevc"}, {"width": 4096, "height": 2160}, {"size_bytes": 9 << 20}])
def test_oversized_and_other_codecs_never_enter_pyav(tmp_path, metadata):
    with patch.object(frames, "av") as binding:
        assert frames._decode(tmp_path / "not-opened", _proof().model_copy(update=metadata), 0, 1) is None
        binding.open.assert_not_called()


def test_eviction_during_concurrent_decode_does_not_deadlock_or_double_count(tmp_path):
    cache = frames.VerifiedPreviewFrames(max_entries=1, max_bytes=32)
    started, proceed = threading.Event(), threading.Event()

    def fallback(_video, seconds, *, frame_rate):
        if seconds == .02:
            started.set()
            assert proceed.wait(timeout=5)
        return str(seconds).encode()

    def get(seconds):
        return cache.extract(tmp_path, tmp_path / "video", _proof(), seconds, isolated=True, frame_rate=12,
                             timeout=1, fallback=fallback)

    assert get(.01) == b"0.01"
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(get, .02)  # Same nominal ordinal, no PTS proof permitting alias.
        try:
            assert started.wait(timeout=5)
            assert get(.20) == b"0.2"  # This must be able to evict the first key while decode is in flight.
        finally:
            proceed.set()
        assert pending.result(timeout=5) == b"0.02"
    assert cache._size == len(b"0.02")


def test_file_replaced_between_manifest_check_and_native_decode_fails_closed(tmp_path):
    path = tmp_path / "replaced.mp4"
    path.write_bytes(b"x" * 100)
    with patch.object(frames, "av") as binding:
        with pytest.raises(RuntimeError, match="changed during extraction"):
            frames._decode(path, _proof(), 0, 1)
        binding.open.assert_not_called()


@needs_ffmpeg
def test_anamorphic_output_preserves_ffmpeg_behavior(clip, tmp_path):
    source, _ = clip
    anamorphic = tmp_path / "nonsquare.mp4"
    _ffmpeg("-i", str(source), "-vf", "setsar=2/1", "-c:v", "libx264", "-threads", "1", str(anamorphic))
    proof = verify_video(anamorphic, 30)
    manager = RenderManager(queue_mode="worker")
    fallback = Mock(wraps=manager._extract_preview_frame)
    result = frames.VerifiedPreviewFrames().extract(tmp_path, anamorphic, proof, .52, isolated=False,
                                                     frame_rate=12, timeout=30, fallback=fallback)
    assert fallback.call_count == 1
    assert _pixels(result) == _pixels(manager._extract_preview_frame(anamorphic, .52, frame_rate=12))
