"""Measure warm preview-cache lookup only (not rendering or frame extraction).

From services/api: .venv/Scripts/python scripts/benchmark_preview_cache.py
Use the SAME script and --api-root <other-checkout>/services/api to compare revisions.
By default FFmpeg generates a fixed H.264 fixture. --manifest instead uses a verified
copy of an existing native preview. Neither option modifies the project or the original.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--manifest", type=Path, help="Existing local preview manifest, copied into an isolated fixture.")
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--hits", type=int, default=24)
    args = parser.parse_args()
    if args.repeats < 1 or args.hits < 1:
        parser.error("--repeats and --hits must both be positive")
    sys.path.insert(0, str(args.api_root.resolve()))
    from app.render_cache import cached_artifact
    from app.render_identity import ArtifactManifest, RenderEnvironment, RenderIdentity, verify_profile, verify_video

    with tempfile.TemporaryDirectory(prefix="manim-cache-bench-") as directory:
        entry = Path(directory)
        if args.manifest is None:
            video = entry / f"output-{'a' * 32}.mp4"
            subprocess.run([
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                "testsrc2=size=854x480:rate=15:duration=30", "-c:v", "libx264", "-threads", "1",
                "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(video),
            ], check=True, timeout=120)
            verification = verify_video(video, 120)
            identity = RenderIdentity(
                sourceHash="1" * 64, compilerVersion="cache-benchmark", renderProfile={
                    "frameRate": 15, "pixelWidth": 854, "pixelHeight": 480,
                }, environment=RenderEnvironment(fingerprint="0" * 64, engineVersion="fixture",
                                                 dependencies={}, resources={}, cacheable=True, findings=[]),
            )
            stamp = datetime(2026, 1, 1, tzinfo=UTC)
            manifest = ArtifactManifest(identity=identity, artifact=video.name, verification=verification,
                                        startedAt=stamp, completedAt=stamp, environmentStable=True)
        else:
            recorded = ArtifactManifest.model_validate_json(args.manifest.read_bytes())
            if not re.fullmatch(r"output-[0-9a-f]{32}\.mp4", recorded.artifact):
                parser.error("Expected a native preview manifest with a direct named MP4 artifact.")
            video = entry / recorded.artifact
            shutil.copyfile(args.manifest.parent / recorded.artifact, video)
            verification = verify_video(video, 120)
            if verification.sha256 != recorded.verification.sha256 or verification.size_bytes != recorded.verification.size_bytes:
                raise ValueError("Input video differs from its recorded SHA-256 or byte size.")
            # The private machine's environment may correctly be non-cacheable. Construct only a throwaway
            # cacheable fixture so the benchmark measures actual hits rather than instant misses.
            identity = recorded.identity.model_copy(update={
                "environment": recorded.identity.environment.model_copy(update={"cacheable": True, "findings": []}),
            })
            manifest = recorded.model_copy(update={"identity": identity, "environment_stable": True, "verification": verification})
        verify_profile(verification, identity.render_profile)
        (entry / "manifest.json").write_text(manifest.model_dump_json(by_alias=True), encoding="utf-8")

        def hit() -> None:
            if cached_artifact(entry, identity) != video:
                raise RuntimeError("Expected a verified cache hit")

        for _ in range(3):
            hit()
        samples = []
        for _ in range(args.repeats):
            started = time.perf_counter_ns()
            for _ in range(args.hits):
                hit()
            samples.append((time.perf_counter_ns() - started) / args.hits / 1e6)

        # Correctness gate, outside timing, using only the isolated copy.
        before = video.stat()
        with video.open("r+b") as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(bytes([first[0] ^ 1]))
        os.utime(video, ns=(before.st_atime_ns, before.st_mtime_ns))
        if cached_artifact(entry, identity) is not None:
            raise RuntimeError("Changed same-size fixture was incorrectly reused")
        print(json.dumps({
            "benchmark": "warm verified preview lookup", "python": platform.python_version(),
            "platform": platform.system(), "fixture": "existing" if args.manifest else "generated",
            "video_sha256": verification.sha256, "video_bytes": verification.size_bytes, "codec": verification.codec,
            "width": verification.width, "height": verification.height, "frame_rate": verification.frame_rate,
            "duration_s": verification.duration, "warmup": 3, "hits_per_repeat": args.hits,
            "ms_per_hit": [round(ms, 3) for ms in samples], "median_ms_per_hit": round(statistics.median(samples), 3),
            "same_length_mutation": "rejected",
        }, indent=2))


if __name__ == "__main__":
    main()
