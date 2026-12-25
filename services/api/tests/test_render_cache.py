from __future__ import annotations

import json
import multiprocessing
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.render_cache import cache_lock
from app.render_identity import (
    RenderEnvironment,
    RenderIdentity,
    VideoVerification,
    _hash_files,
    content_hash,
    render_identity,
    verify_profile,
    verify_video,
)
from app.rendering import RenderManager
from app.resource_fingerprints import resource_group


def environment(fingerprint: str = "0") -> RenderEnvironment:
    return RenderEnvironment(fingerprint=fingerprint * 64, engineVersion="0.21.0",
                             dependencies={"manim": "0.21.0"}, resources={}, cacheable=True, findings=[])


def identity() -> RenderIdentity:
    return RenderIdentity(irDigest="2" * 64, sourceHash="3" * 64, compilerVersion="test",
                          renderProfile={"frameRate": 12, "quality": "preview", "pixelWidth": 320, "pixelHeight": 180},
                          environment=environment())


def verify_fixture(path: Path, _timeout: int) -> VideoVerification:
    return VideoVerification(sha256=content_hash(path), sizeBytes=path.stat().st_size,
                             codec="h264", width=320, height=180, frameRate="12/1", duration=1)


def hold_cache_lock(root: str, ready, release) -> None:
    with cache_lock(Path(root), "a" * 64, 5) as acquired:
        if acquired:
            ready.set()
            release.wait(15)


class RenderCacheTests(unittest.TestCase):
    def test_native_lock_excludes_a_second_process(self) -> None:
        context = multiprocessing.get_context("spawn")
        ready, release = context.Event(), context.Event()
        with tempfile.TemporaryDirectory() as directory:
            process = context.Process(target=hold_cache_lock, args=(directory, ready, release))
            process.start()
            try:
                self.assertTrue(ready.wait(15), "The preview lock holder did not start.")
                with cache_lock(Path(directory), "a" * 64, .1) as acquired:
                    self.assertFalse(acquired)
            finally:
                release.set()
                process.join(10)
                if process.is_alive():
                    process.terminate()
                    process.join(5)
            self.assertEqual(process.exitcode, 0)
            with cache_lock(Path(directory), "a" * 64, 1) as acquired:
                self.assertTrue(acquired)

    def test_invalid_video_metadata_and_failed_decode_cannot_be_verified(self) -> None:
        metadata = {"streams": [{"codec_name": "h264", "width": 320, "height": 180,
                                "r_frame_rate": "12/1", "avg_frame_rate": "12/1"}],
                    "format": {"duration": "nan"}}
        with patch("app.render_identity.shutil.which", return_value="tool"), \
                patch("app.render_identity.subprocess.run", return_value=SimpleNamespace(stdout=json.dumps(metadata))):
            with self.assertRaises(ValueError):
                verify_video(Path("fixture.mp4"), 5)
        metadata["format"]["duration"] = "1"
        with patch("app.render_identity.shutil.which", return_value="tool"), \
                patch("app.render_identity.subprocess.run", side_effect=[
                    SimpleNamespace(stdout=json.dumps(metadata)), subprocess.CalledProcessError(1, "ffmpeg"),
                ]):
            with self.assertRaises(RuntimeError):
                verify_video(Path("fixture.mp4"), 5)
        metadata["streams"][0]["avg_frame_rate"] = "4230000/352441"
        with tempfile.TemporaryDirectory() as directory, \
                patch("app.render_identity.shutil.which", return_value="tool"), \
                patch("app.render_identity.subprocess.run", return_value=SimpleNamespace(stdout=json.dumps(metadata))):
            path = Path(directory) / "video.mp4"
            path.write_bytes(b"verified-fixture")
            verification = verify_video(path, 5)
            verify_profile(verification, {"frameRate": 12, "pixelWidth": 320, "pixelHeight": 180})
            self.assertEqual(verification.frame_rate, "12/1")
            self.assertEqual(verification.average_frame_rate, "4230000/352441")

    def test_probe_and_decode_share_the_verification_deadline(self) -> None:
        metadata = {"streams": [{"codec_name": "h264", "width": 320, "height": 180,
                                "r_frame_rate": "12/1", "avg_frame_rate": "12/1"}],
                    "format": {"duration": "1"}}
        with tempfile.TemporaryDirectory() as directory, \
                patch("app.render_identity.shutil.which", return_value="tool"), \
                patch("app.render_identity.time.monotonic", side_effect=[1.0, 4.5]), \
                patch("app.render_identity.subprocess.run", return_value=SimpleNamespace(stdout=json.dumps(metadata))) as run:
            path = Path(directory) / "video.mp4"
            path.write_bytes(b"verified-fixture")
            verify_video(path, 120, deadline=5)
            self.assertEqual([call.kwargs["timeout"] for call in run.call_args_list], [4.0, 0.5])

    def test_dependency_and_scene_changes_have_distinct_content_keys(self) -> None:
        original = identity()
        variants = [
            original.model_copy(update={"ir_digest": "4" * 64}),
            original.model_copy(update={"compiler_version": "changed"}),
            original.model_copy(update={"source_hash": "5" * 64}),
            original.model_copy(update={"render_profile": {"quality": "production"}}),
            original.model_copy(update={"asset_hashes": {"asset": "6" * 64}}),
            original.model_copy(update={"environment": environment("7")}),
        ]
        self.assertEqual(len({original.cache_key(), *(value.cache_key() for value in variants)}), 7)
        with patch("app.render_identity.capture_environment", return_value=environment()):
            first = render_identity("one", ir_digest="1", compiler="v1", profile={"frameRate": 12})
            second = render_identity("two", ir_digest="1", compiler="v1", profile={"frameRate": 12})
        self.assertNotEqual(first.cache_key(), second.cache_key())

    def test_compiler_version_fingerprints_modules_in_subpackages(self) -> None:
        import app.render_identity as identity_module

        root = Path(identity_module.__file__).parent
        hashed: list[str] = []
        with patch.dict(os.environ, {"MANIM_STUDIO_DEV_RELOAD": "1"}), patch.object(
            identity_module, "source_digest", side_effect=lambda path: hashed.append(path.relative_to(root).as_posix()) or "0"
        ):
            identity_module.compiler_version()
        self.assertIn("compiler.py", hashed)
        self.assertIn("catalog/compiler.py", hashed)
        self.assertIn("catalog/physics_compiler.py", hashed)
        self.assertFalse(any("__pycache__" in name for name in hashed))

    def test_resource_content_changes_invalidate_even_when_size_and_timestamp_match(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            resource = Path(directory) / "font.bin"
            resource.write_bytes(b"old")
            stamp = resource.stat()
            first = _hash_files({resource})
            group_before = resource_group((Path(directory),))
            resource.write_bytes(b"new")
            os.utime(resource, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertNotEqual(first, _hash_files({resource}))
            self.assertNotEqual(group_before, resource_group((Path(directory),)))

    def test_concurrent_preview_requests_publish_one_verified_video_and_rebuild_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": directory}), \
                patch("app.rendering.render_identity", return_value=identity()), \
                patch("app.rendering.capture_environment", return_value=environment()), \
                patch("app.rendering.verify_video", side_effect=verify_fixture):
            managers = [RenderManager(queue_mode="worker"), RenderManager(queue_mode="worker")]
            def render(_code, video, _entry, **_kwargs):
                time.sleep(.1)
                video.write_bytes(b"verified-video")
            renderer = Mock(side_effect=render)
            for manager in managers:
                manager._render_preview_video = renderer
                manager._extract_preview_frame = Mock(return_value=b"png")
            with ThreadPoolExecutor(max_workers=2) as pool:
                requests = [pool.submit(manager.preview_frame, "# scene", .5) for manager in managers]
                self.assertEqual([future.result(timeout=10)[0] for future in requests], [b"png", b"png"])
            self.assertEqual(renderer.call_count, 1)
            video, = (Path(directory) / "previews" / identity().cache_key()).glob("output-*.mp4")
            video.write_bytes(b"corrupted-data")
            self.assertEqual(managers[0].preview_frame("# scene", .75)[0], b"png")
            self.assertEqual(renderer.call_count, 2)

    def test_incomplete_environment_and_interrupted_publication_cannot_be_reused(self) -> None:
        incomplete = identity().model_copy(update={"environment": environment().model_copy(update={"cacheable": False})})
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": directory}), \
                patch("app.rendering.render_identity", return_value=incomplete), \
                patch("app.rendering.capture_environment", return_value=incomplete.environment), \
                patch("app.rendering.verify_video", side_effect=verify_fixture):
            manager = RenderManager(queue_mode="worker")
            def render(_code, video, _entry, **_kwargs):
                video.write_bytes(b"video")
            manager._render_preview_video = Mock(side_effect=render)
            manager._extract_preview_frame = Mock(return_value=b"png")
            manager.preview_frame("# scene", 0)
            manager.preview_frame("# scene", .5)
            self.assertEqual(manager._render_preview_video.call_count, 2)
            with patch("app.rendering.atomic_json", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    manager.preview_frame("# scene", .5)
            manager.preview_frame("# scene", .5)
            self.assertEqual(manager._render_preview_video.call_count, 4)

    def test_frame_extraction_runs_while_the_cache_entry_is_locked(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": directory}), \
                patch("app.rendering.render_identity", return_value=identity()), \
                patch("app.rendering.capture_environment", return_value=environment()), \
                patch("app.rendering.verify_video", side_effect=verify_fixture):
            manager = RenderManager(queue_mode="worker")
            manager._render_preview_video = Mock(side_effect=lambda _code, video, _entry, **_kwargs:
                                                 video.write_bytes(b"verified-video"))
            observed: list[tuple[bool, bool, int]] = []

            def extract(video: Path, _time: float, *, frame_rate: int) -> bytes:
                # A separate handle stands in for another process trying to prune or republish.
                with cache_lock(Path(directory) / "previews", identity().cache_key(), 0) as acquired:
                    observed.append((acquired, video.is_file(), frame_rate))
                return b"png"

            manager._extract_preview_frame = Mock(side_effect=extract)
            manager.preview_frame("# scene", .25)
            manager.preview_frame("# scene", .5)
            self.assertEqual(observed, [(False, True, 12), (False, True, 12)])
            self.assertEqual(manager._render_preview_video.call_count, 1)


def _encode_fixture(path: Path, frame_rate: int, duration: float, gop: int) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc2=size=160x90:rate={frame_rate}:duration={duration}", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
                    str(path)], check=True, timeout=60)


def _decoded_frame(video: Path, index: int) -> bytes:
    """Decode from the first frame and select one frame by index as an independent reference."""
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf",
                           rf"select=eq(n\,{index})", "-fps_mode", "passthrough", "-frames:v", "1",
                           "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
                          check=True, capture_output=True, timeout=60).stdout


def _keyframe_times(video: Path) -> set[float]:
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
                            "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(video)],
                           check=True, capture_output=True, text=True, timeout=60).stdout
    return {round(float(value.strip(",")), 6) for value in probe.split()}


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe are required")
class PreviewFrameExtractionTests(unittest.TestCase):
    def test_input_seeking_matches_full_decode_at_non_keyframe_timestamps(self) -> None:
        manager = RenderManager(queue_mode="worker")
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "clip.mp4"
            _encode_fixture(video, 24, 2, gop=12)
            keyframes = _keyframe_times(video)
            self.assertEqual(keyframes, {0.0, .5, 1.0, 1.5})
            # Exact frame times and midpoints between frames, all away from keyframes.
            for index, offset in ((7, 0), (13, 0), (23, .5), (41, .25), (46, 0)):
                at = (index + offset) / 24
                self.assertNotIn(round(at, 6), keyframes)
                expected = _decoded_frame(video, index if offset == 0 else index + 1)
                self.assertEqual(manager._extract_preview_frame(video, at, frame_rate=24), expected, at)

    def test_timestamps_after_the_last_frame_return_it_at_one_frame_per_second(self) -> None:
        manager = RenderManager(queue_mode="worker")
        with tempfile.TemporaryDirectory() as directory:
            for duration in (1, 3):
                video = Path(directory) / f"clip-{duration}.mp4"
                _encode_fixture(video, 1, duration, gop=250)
                last = _decoded_frame(video, duration - 1)
                for at in (duration - 1 + .5, duration, duration + 4):
                    self.assertEqual(manager._extract_preview_frame(video, at, frame_rate=1), last,
                                     (duration, at))
                if duration > 1:
                    self.assertNotEqual(manager._extract_preview_frame(video, 0, frame_rate=1), last)

    def test_output_seeking_fallback_when_input_seeking_fails(self) -> None:
        manager = RenderManager(queue_mode="worker")
        real_run = subprocess.run
        commands: list[list[str]] = []

        def run(command, *args, **kwargs):
            commands.append(command)
            if "-accurate_seek" in command:
                return subprocess.CompletedProcess(command, 1, b"", b"seek failed")
            return real_run(command, *args, **kwargs)

        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "clip.mp4"
            _encode_fixture(video, 12, 1, gop=6)
            with patch("app.rendering.subprocess.run", side_effect=run):
                image = manager._extract_preview_frame(video, 7 / 12, frame_rate=12)
            self.assertEqual(image, _decoded_frame(video, 7))
            self.assertEqual(len(commands), 2)
            self.assertLess(commands[1].index("-i"), commands[1].index("-ss"))
