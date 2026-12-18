"""Measure *extraction only* on the same fully verified synthetic local render; never measures arbitrary input.

Run from services/api: uv run python scripts/benchmark_verified_preview_frames.py --repeats 3
"""
from __future__ import annotations

import argparse
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path

import av
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.render_identity import verify_video  # noqa: E402
from app.rendering import RenderManager  # noqa: E402
from app.rendering.preview_frames import VerifiedPreviewFrames  # noqa: E402

TIMES = [0, .501, 1.25, 2, 3.99, .501]


def pixels(png: bytes) -> bytes:
    with Image.open(BytesIO(png)) as decoded:
        return decoded.convert("RGB").tobytes()


def sweep(extract) -> tuple[float, list[bytes]]:
    started = time.perf_counter()
    images = [extract(t) for t in TIMES]
    return (time.perf_counter() - started) * 1000, images


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    n = parser.parse_args().repeats
    if n < 1:
        parser.error("--repeats must be at least 1")
    with tempfile.TemporaryDirectory(prefix="manim-preview-phase1-") as tmp:
        video = Path(tmp) / "fixture.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=854x480:rate=15:duration=4", "-c:v", "libx264", "-threads", "1",
                        "-g", "15", "-keyint_min", "15", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
                        str(video)], check=True, timeout=60)
        proof = verify_video(video, 30)
        manager = RenderManager(queue_mode="worker")

        def old(at):
            return manager._extract_preview_frame(video, at, frame_rate=15)

        def extractor(cache):
            def native(at):
                def unexpected(*_args, **_kwargs):
                    raise RuntimeError("PyAV path unavailable; this host cannot be used for a native-speed claim.")
                return cache.extract(video.parent, video, proof, at, isolated=False, frame_rate=15, timeout=30, fallback=unexpected)
            return native

        hot = extractor(VerifiedPreviewFrames())
        _, reference = sweep(old)
        reference_pixels = [pixels(image) for image in reference]
        sweep(hot)
        times: dict[str, list[float]] = {"ffmpeg": [], "fresh_cache": [], "warm_cache": []}
        for index in range(n):
            implementations = [("ffmpeg", old), ("fresh_cache", extractor(VerifiedPreviewFrames())), ("warm_cache", hot)]
            for name, implementation in (implementations if index % 2 == 0 else reversed(implementations)):
                elapsed, images = sweep(implementation)
                times[name].append(elapsed)
                if [pixels(image) for image in images] != reference_pixels:
                    raise RuntimeError(f"{name}: decoded RGB differs from FFmpeg")
        print(platform.platform(), "PyAV", av.__version__, subprocess.check_output(
            ["ffmpeg", "-version"], text=True).splitlines()[0])
        print(f"H.264 854x480 15fps 4s GOP15, seek seconds {TIMES}; {n} sweeps per mode; fixture sha256={proof.sha256}")
        medians = {name: statistics.median(rows) for name, rows in times.items()}
        for name, median in medians.items():
            print(f"{name}: median {median:.3f} ms/sweep, {medians['ffmpeg']/median:.2f}x vs CLI; samples_ms="
                  + ", ".join(f"{t:.3f}" for t in times[name]))
        print("Decoded RGB identical at every measured timestamp. Manim scene rendering and manifest lookup are not timed.")


if __name__ == "__main__":
    main()
