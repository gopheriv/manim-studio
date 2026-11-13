"""Compare preview frame extraction with output seeking and accurate input seeking.

Usage (from services/api):
    python scripts/benchmark_preview_seek.py [--repeats 7] [--keep DIR]

The script encodes a synthetic 854x480, 24 fps, 60-second H.264 clip with FFmpeg's
testsrc2 source, then times the previous output-seeking command and the current
RenderManager extraction at several timestamps. It reports whether the PNG bytes
match and the median wall time per command. Results depend on the host and FFmpeg
build, so record them together with both.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rendering import RenderManager  # noqa: E402

TIMES = (0.5, 12.3125, 30.02, 45.5417, 57.1875, 59.99)
OUTPUT = ["-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"]


def encode(path: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=854x480:rate=24:duration=60", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(path)], check=True)


def output_seek(video: Path, at: float) -> bytes:
    """The command used before input seeking: decode from the start and discard frames before `at`."""
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video),
                             "-ss", f"{at:.6f}", *OUTPUT], capture_output=True, check=True)
    if not result.stdout:
        result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-sseof", "-0.25",
                                 "-i", str(video), "-vf", "reverse", *OUTPUT], capture_output=True, check=True)
    return result.stdout


def timed(function, *args, **kwargs) -> tuple[bytes, float]:
    started = time.perf_counter()
    value = function(*args, **kwargs)
    return value, time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--keep", type=Path, help="Reuse or keep the encoded clip in this directory.")
    arguments = parser.parse_args()
    if not shutil.which("ffmpeg"):
        print("FFmpeg is required.", file=sys.stderr)
        return 2
    version = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    with tempfile.TemporaryDirectory() as scratch:
        folder = arguments.keep or Path(scratch)
        folder.mkdir(parents=True, exist_ok=True)
        video = folder / "seek-benchmark-854x480-24fps-60s.mp4"
        if not video.is_file():
            encode(video)
        manager = RenderManager(queue_mode="worker")
        print(version)
        print(f"clip={video.name} bytes={video.stat().st_size} repeats={arguments.repeats}")
        print("time_s  same  old_median_s  new_median_s  speedup  png_sha256")
        mismatches = 0
        for at in TIMES:
            old_times, new_times, same = [], [], True
            for _ in range(arguments.repeats):
                old, old_elapsed = timed(output_seek, video, at)
                new, new_elapsed = timed(manager._extract_preview_frame, video, at, frame_rate=24)
                same = same and old == new
                old_times.append(old_elapsed)
                new_times.append(new_elapsed)
            mismatches += not same
            old_median, new_median = statistics.median(old_times), statistics.median(new_times)
            print(f"{at:7.4f}  {'yes' if same else 'NO ':3}  {old_median:12.3f}  {new_median:12.3f}  "
                  f"{old_median / new_median:6.2f}x  {hashlib.sha256(new).hexdigest()[:16]}")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
