"""Benchmark final audio mux for a 12-question lesson with the same reveal cue reused.

Run from services/api with its Python; --api-root can point at either checkout.
Input generation is outside timing. Compare decoded stream hashes and median time;
the timed step writes an MP4, but does not include rendering the silent animation.
"""
from __future__ import annotations

import argparse
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def assets(root):
    common = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i"]
    video, audio = root / "lesson.mp4", root / "reveal.wav"
    subprocess.run([*common, "testsrc2=s=640x360:r=24:d=12", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(video)], check=True)
    subprocess.run([*common, "sine=frequency=440:duration=0.45", str(audio)], check=True)
    return video, audio


def parts(audio, count):
    from app.schemas import AudioClip
    return [(AudioClip(id=f"cue-{i}", label="Reveal", kind="sfx", assetId="reveal",
                       start=float(i), trimStart=(i % 3) * 0.025), audio) for i in range(count)]


def decoded(video):
    return subprocess.check_output(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video),
                                    "-map", "0:v", "-map", "0:a", "-f", "streamhash", "-hash", "sha256", "-"],
                                   text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    sys.path.insert(0, str(args.api_root.resolve()))
    from app.services.audio import mux_audio_tracks

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        source, audio = assets(folder)
        for count in (1, 12):
            dest, clips = folder / f"output-{count}.mp4", parts(audio, count)
            mux_audio_tracks(source, clips, dest)  # warm up disk and codecs
            times = []
            for _ in range(args.repeats):
                start = time.perf_counter()
                mux_audio_tracks(source, clips, dest)
                times.append(time.perf_counter() - start)
            print(f"{count} clip(s): median {statistics.median(times):.3f}s, decoded streams:\n{decoded(dest)}")


if __name__ == "__main__":
    main()
