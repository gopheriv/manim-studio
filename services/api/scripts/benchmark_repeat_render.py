"""Measure changed-scene native preview and export latency, with decoded-pixel and manifest checks.

Use this script from the candidate checkout, pointing --repo at either revision. The API needs its
development dependencies, FFmpeg, ffprobe and Manim. No network service or existing project is used.
See scripts/performance/README.md for the workload and how to interpret the output.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import logging
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

HERE = Path(__file__).resolve().parents[3]
FIXTURE = "examples/animation_stagger_two_reveals.json"
PARITY = ("frames", "frameList", "resolution", "duration", "rate", "stillRGB")
EVENTS = {"preview_cache", "preview_sections", "native_worker", "native_worker_ready", "render_finished"}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Evidence(logging.Handler):
    """Retain controlled benchmark events only, not request or user content."""

    def __init__(self):
        super().__init__()
        self.items = []

    def emit(self, record):
        try:
            event = json.loads(record.getMessage())
        except (TypeError, ValueError):
            return
        if not isinstance(event, dict):
            return
        if event.get("event") in EVENTS or (
            event.get("event") == "stage" and event.get("stage") == "preview_native_render"
        ):
            keys = ("event", "stage", "duration_ms", "native_duration_ms", "mode", "kind", "ready",
                    "reason", "hit", "hits", "sections", "eligible", "outcome")
            self.items.append({k: event[k] for k in keys if k in event})


def checked(response, status):
    if response.status_code != status:
        raise RuntimeError(f"Unexpected {response.status_code}, expected {status}: {response.text[:1000]}")
    return response


def attest(video: Path, manifest: dict, ffmpeg: str) -> dict:
    verification = manifest["verification"]
    actual = digest(video.read_bytes())
    if not (verification["decoded"] and actual == verification["sha256"] and manifest["environmentStable"]):
        raise RuntimeError("Failed the production artifact integrity or environment-stability check")
    # Hash decoded RGB pixels *and* packet times for every frame, including the edited tail.
    frames = subprocess.check_output([ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-i", str(video),
                                     "-map", "0:v:0", "-an", "-c:v", "rawvideo", "-pix_fmt", "rgb24",
                                     "-f", "framemd5", "-hash", "sha256", "-"], timeout=60)
    rows = [line.decode().strip() for line in frames.splitlines() if line and not line.startswith(b"#")]
    profile = manifest["identity"]["renderProfile"]
    if not rows or (verification["width"], verification["height"], verification["frameRate"]) != (320, 180, "12/1"):
        raise RuntimeError("Decoded frame count or requested render profile is incorrect")
    return {"artifact": actual, "frameList": digest("\n".join(rows).encode()), "frames": len(rows),
            "resolution": [profile["pixelWidth"], profile["pixelHeight"]], "rate": verification["frameRate"],
            "duration": verification["duration"], "ir": manifest["identity"]["irDigest"],
            "sourceHash": manifest["identity"]["sourceHash"], "engine": manifest["identity"]["environment"]["engineVersion"]}


def run_preview(client, payload, scratch, extra_context):
    before = set((scratch / "data" / "previews").glob("*/manifest.json"))
    started = time.perf_counter()
    response = checked(client.post("/api/graphs/preview-frame", json={**payload, "time": 1.5, **extra_context}), 200)
    seconds = time.perf_counter() - started
    new = set((scratch / "data" / "previews").glob("*/manifest.json")) - before
    if len(new) != 1:
        raise RuntimeError("Expected a distinct cache entry for each edited scene, not a whole-artifact cache hit")
    path, = new
    manifest = json.loads(path.read_text(encoding="utf-8"))
    with Image.open(io.BytesIO(response.content)) as image:
        still = digest(image.convert("RGB").tobytes())
    return seconds, path.parent / manifest["artifact"], manifest, {"stillRGB": still}


def run_export(client, payload, scratch, index):
    started = time.perf_counter()
    queued = checked(client.post("/api/renders", json=payload), 202).json()
    while time.perf_counter() - started < 120:
        job = checked(client.get(f"/api/renders/{queued['id']}"), 200).json()
        if job["status"] in {"succeeded", "cancelled", "failed"}:
            break
        time.sleep(.05)
    else:
        raise RuntimeError("Render exceeded 120 seconds")
    seconds = time.perf_counter() - started
    if job["status"] != "succeeded":
        raise RuntimeError(checked(client.get(job["logsUrl"]), 200).text[-2000:])
    manifest = checked(client.get(job["manifestUrl"]), 200).json()
    if (manifest["sceneId"], manifest["revision"]) != (payload["sceneId"], payload["revision"]):
        raise RuntimeError("Resolved artifact was not produced for the requested scene revision")
    video = scratch / f"export-{index}.mp4"
    video.write_bytes(checked(client.get(job["artifactUrl"]), 200).content)
    return seconds, video, manifest, {}


def timed_startup(api: Path, expression: str) -> list[float]:
    times = []
    for _ in range(3):
        started = time.perf_counter()
        subprocess.run([sys.executable, "-c", expression], cwd=api, capture_output=True, check=True, timeout=60)
        times.append(time.perf_counter() - started)
    return times


def median_edited(runs, mode):
    return statistics.median(r["seconds"] for r in runs if r["mode"] == mode and r["edit"] > 0)


def compare(report, baseline, minimum):
    before = {(r["mode"], r["edit"]): r for r in baseline["runs"]}
    modes = {r["mode"] for r in report["runs"]}
    keys = {(r["mode"], r["edit"]) for r in report["runs"]}
    if keys != {k for k in before if k[0] in modes}:
        raise RuntimeError("Different edit counts; use matching fixtures/runs for a valid comparison")
    for r in report["runs"]:
        old = before[(r["mode"], r["edit"])]
        for key in PARITY:
            if old.get(key) != r.get(key):
                raise RuntimeError(f"{r['mode']} edit {r['edit']}: {key} differs from reference")
    for mode in sorted({r["mode"] for r in report["runs"]}):
        speedup = median_edited(baseline["runs"], mode) / median_edited(report["runs"], mode)
        print(f"{mode} median after edit: {speedup:.2f}x reference (exact decoded frames)")
        if minimum and speedup < minimum:
            raise RuntimeError(f"{mode}: below requested {minimum}x minimum")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=HERE, help="Trusted checkout to benchmark (must contain the bundled fixture).")
    parser.add_argument("--output", type=Path, required=True, help="New JSON report; existing files are not overwritten.")
    parser.add_argument("--compare", type=Path, help="Previous report on the same machine, fixture and exact edit count.")
    parser.add_argument("--min-speedup", type=float, help="Optional threshold for each requested mode; requires --compare.")
    parser.add_argument("--runs", type=int, choices=range(2, 13), default=4)
    parser.add_argument("--mode", choices=["preview", "render", "both"], default="both")
    parser.add_argument("--saved-preview", action="store_true", help="Send authorized saved-project/scene context for preview.")
    parser.add_argument("--wait-ready", action="store_true", help="Measure think time separately before changed-scene requests.")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error(f"Output already exists: {output}")
    if args.min_speedup and (not args.compare or args.min_speedup <= 0):
        parser.error("--min-speedup requires a positive factor and --compare")
    reference = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
    repo = args.repo.resolve()
    api = repo / "services" / "api"
    doc = json.loads((repo / FIXTURE).read_text(encoding="utf-8"))
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        raise RuntimeError("ffmpeg and ffprobe must be on PATH")
    # Do not override hosted/sandbox policy or accidentally benchmark a shared/live backend.
    if any(os.environ.get(k) for k in ("DATABASE_URL", "MANIM_STUDIO_DATABASE_URL", "MANIM_STUDIO_RENDERER_URL",
                                        "MANIM_STUDIO_API_TOKEN", "MANIM_STUDIO_RENDER_SANDBOX", "MANIM_STUDIO_SANDBOX_SOCKET")):
        raise RuntimeError("Use a clean local development shell without a configured server/database/sandbox")
    if (os.environ.get("MANIM_STUDIO_ACCESS_MODE", "local") != "local"
            or os.environ.get("MANIM_STUDIO_ARTIFACT_STORE", "local") != "local"):
        raise RuntimeError("A local access mode and local artifacts are required")
    os.environ.update(MANIM_STUDIO_RENDER_QUEUE="local", MANIM_STUDIO_LLM_PROVIDER="disabled",
                      MANIM_STUDIO_EMBEDDING_PROVIDER="none", MANIM_STUDIO_VISION_PROVIDER="disabled",
                      MANIM_STUDIO_QDRANT_URL="", MANIM_STUDIO_REDIS_RATE_LIMITS="false")
    sys.path.insert(0, str(api))
    os.chdir(api)
    report = {"fixture": FIXTURE, "savedPreview": args.saved_preview, "waitReady": args.wait_ready,
              "pythonVersion": sys.version, "timings": {}, "runs": []}
    with tempfile.TemporaryDirectory(prefix="manim-repeat-bench-") as directory:
        scratch = Path(directory)
        os.environ["MANIM_STUDIO_DATA_DIR"] = str(scratch / "data")
        for key, expression in (("python", "pass"), ("manim", "import manim")):
            report["timings"][key] = timed_startup(api, expression)
        from app.db import dispose_engines
        from app.main import app, render_manager
        from app.telemetry import logger

        recorder = Evidence()
        logger.addHandler(recorder)
        original_level = logger.level
        logger.setLevel(logging.INFO)
        try:
            with TestClient(app) as client:
                extra = {}
                if args.saved_preview:
                    project = checked(client.post("/api/projects", json=doc), 201).json()
                    extra = {"projectId": project["id"], "sceneId": project["activeSceneId"]}
                for mode in (["preview", "render"] if args.mode == "both" else [args.mode]):
                    identities = set()
                    for i in range(args.runs):
                        body = copy.deepcopy({k: doc[k] for k in ("graph", "scene", "timeline")})
                        body["scene"].update(pixelWidth=320, pixelHeight=180, frameRate=12, quality="preview")
                        body["timeline"][-1]["duration"] = (2 + i) / 4
                        wait = 0.0
                        if i and args.wait_ready:
                            started = time.perf_counter()
                            pool = getattr(render_manager, "_warm_pool", None)
                            while pool and not pool.ready and time.perf_counter() - started < 20:
                                time.sleep(.02)
                            if not pool or not pool.ready:
                                raise RuntimeError("No eligible standby became ready in 20 seconds")
                            wait = time.perf_counter() - started
                        first = len(recorder.items)
                        if mode == "preview":
                            seconds, video, manifest, extra_record = run_preview(client, body, scratch, extra)
                        else:
                            body.update(sceneId="phase-five-stagger", revision=f"edit-{i}")
                            seconds, video, manifest, extra_record = run_export(client, body, scratch, i)
                        record = {"mode": mode, "edit": i, "seconds": seconds, "waitSeconds": wait,
                                  **attest(video, manifest, ffmpeg), **extra_record}
                        if record["ir"] in identities or not record["ir"]:
                            raise RuntimeError("Expected unique render identity after an edit")
                        identities.add(record["ir"])
                        if record["frames"] != 30 + 3 * i:
                            raise RuntimeError("Rendered duration/frame count does not include the edited tail")
                        record["events"] = recorder.items[first:]
                        report["runs"].append(record)
                        print(f"{mode} edit {i}: {seconds:.3f}s + {wait:.3f}s deliberate wait; {record['frames']} frames", flush=True)
        finally:
            logger.removeHandler(recorder)
            logger.setLevel(original_level)
            render_manager.shutdown(wait=True)
            dispose_engines()
    with output.open("x", encoding="utf-8") as result:
        json.dump(report, result, indent=2)
    if reference:
        compare(report, reference, args.min_speedup)


if __name__ == "__main__":
    main()
