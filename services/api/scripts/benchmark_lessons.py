"""Measure how many storyboard claims a live AI lesson verifies, and where its time goes.

Runs one case of ``tests/fixtures/lesson_eval.json`` through the real pipeline endpoint (in process, with the configured
model provider), records each claim's outcome, the run's stage log, its beats and renders, and the stage telemetry
(model calls, compiler passes, render jobs), and appends the result to a JSON lines file. ``--summary`` reports claims
by outcome, lesson status, beats built and time per stage across the recorded runs, per label and case.

    MANIM_STUDIO_LLM_PROVIDER=codex python scripts/benchmark_lessons.py --case derivative_x2 --out results.jsonl --label baseline
    python scripts/benchmark_lessons.py --summary --out results.jsonl

A run is waited on until it ends or for its own deadline (``MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS``, default 1800) plus
a margin, so the benchmark never reports an unfinished run as a result. Run long cases in the background.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

API_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(API_ROOT))

DATASET = API_ROOT / "tests" / "fixtures" / "lesson_eval.json"
ACTIVE = {"created", "storyboarding", "lowering", "retrieving", "proposing", "validating", "repairing", "simulating",
          "rendering_preview", "inspecting"}
OUTCOMES = ("verified", "disproved", "unsupported", "skipped")
TELEMETRY_LOGGER = "uvicorn.error.manim_studio"


class TelemetryRecorder(logging.Handler):
    """Collects the API's ``stage`` and ``render_finished`` telemetry records, stamped with seconds since the start."""

    def __init__(self, started: float) -> None:
        super().__init__(logging.INFO)
        self.started = started
        self.records: list[dict[str, Any]] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            data = json.loads(record.getMessage())
        except (TypeError, ValueError):
            return
        if isinstance(data, dict) and data.get("event") in {"stage", "render_finished"}:
            data["t"] = round(time.monotonic() - self.started, 1)
            self.records.append(data)


def telemetry_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Seconds and counts per telemetry stage (model calls split by operation), and each finished render."""
    stages: dict[str, dict[str, float]] = defaultdict(lambda: {"count": 0, "seconds": 0.0, "errors": 0})
    model_calls = []
    renders = []
    for item in records:
        if item["event"] == "render_finished":
            renders.append({"jobId": item.get("job_id"), "outcome": item.get("outcome"),
                            "seconds": round((item.get("duration_ms") or 0) / 1000, 1),
                            "nativeSeconds": round((item.get("native_duration_ms") or 0) / 1000, 1), "t": item["t"]})
            continue
        name = item.get("stage", "?") + (f":{item['operation']}" if item.get("operation") else "")
        stages[name]["count"] += 1
        stages[name]["seconds"] += (item.get("duration_ms") or 0) / 1000
        stages[name]["errors"] += item.get("outcome") == "error"
        if item.get("stage") == "model_generation":
            model_calls.append({"operation": item.get("operation"), "seconds": round((item.get("duration_ms") or 0) / 1000, 1),
                                "outcome": item.get("outcome"), "errorType": item.get("error_type"), "t": item["t"]})
    return {"stages": {name: {**values, "seconds": round(values["seconds"], 1)} for name, values in sorted(stages.items())},
            "modelCalls": model_calls, "renders": renders}


def stage_seconds(log: list[dict[str, Any]]) -> dict[str, float]:
    """Seconds per pipeline stage from the run's stage log (a stage that ran twice, e.g. after a repair, is summed)."""
    totals: dict[str, float] = defaultdict(float)
    for entry in log:
        totals[entry["stage"]] += entry.get("durationMs", 0) / 1000
    return {stage: round(seconds, 1) for stage, seconds in totals.items()}


def run_case(case: dict, *, timeout: float | None = None) -> dict:
    """Run one lesson through POST /api/ai/pipeline-runs and return its claim outcomes and timings."""
    from fastapi.testclient import TestClient

    from app.main import app

    if timeout is None:
        timeout = int(os.environ.get("MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS", "") or 1800) + 120
    started = time.monotonic()
    recorder = TelemetryRecorder(started)
    telemetry = logging.getLogger(TELEMETRY_LOGGER)
    previous_level = telemetry.level
    telemetry.addHandler(recorder)
    telemetry.setLevel(logging.INFO)
    try:
        with TestClient(app) as client:
            response = client.post("/api/ai/pipeline-runs", json={"graph": {"nodes": [], "edges": []}, "prompt": case["prompt"],
                                                                   "projectId": "lesson-benchmark", "sceneId": case["id"]})
            response.raise_for_status()
            run_id = response.json()["id"]
            run = response.json()
            while time.monotonic() - started < timeout:
                run = client.get(f"/api/ai/proposal-runs/{run_id}").json()
                if run["status"] not in ACTIVE:
                    break
                time.sleep(3)
    finally:
        telemetry.removeHandler(recorder)
        telemetry.setLevel(previous_level)
    pipeline = run.get("pipeline") or {}
    claims = [{"beat": beat["id"], **{key: claim.get(key) for key in ("id", "kind", "statement", "checkNodeId", "outcome", "detail")}}
              for beat in pipeline.get("beats", []) for claim in beat.get("claims", [])]
    beats = pipeline.get("beats", [])
    storyboard = pipeline.get("storyboard") or {}
    return {
        "case": case["id"], "status": run["status"], "failureStatus": run.get("failureStatus"),
        "benchmarkTimedOut": run["status"] in ACTIVE,
        "seconds": round(time.monotonic() - started), "error": pipeline.get("error"),
        "beatsPlanned": len(storyboard.get("beats", [])) or len(beats), "beats": len(beats),
        "beatsBuilt": sum(beat.get("status") == "lowered" for beat in beats),
        "lesson": (pipeline.get("lesson") or {}).get("status"), "claims": claims,
        "outcomes": dict(Counter(claim["outcome"] for claim in claims)),
        "stageSeconds": stage_seconds(pipeline.get("log", [])),
        "stageLog": pipeline.get("log", []),
        "beatTimes": [{key: beat.get(key) for key in ("id", "status", "attempts", "durationMs", "detail")} for beat in beats],
        "renderJobs": pipeline.get("renders", []),
        "preview": {key: (pipeline.get("preview") or {}).get(key) for key in ("status", "attempts")},
        "repairs": [{key: item.get(key) for key in ("stage", "outcome", "issues")} for item in pipeline.get("repairs", [])],
        "twinHistory": pipeline.get("twinHistory", []),
        "telemetry": telemetry_summary(recorder.records),
    }


def summarize(results: list[dict]) -> dict:
    """Totals per label, and per case within it: claims by outcome, lesson status, beats built and time per stage."""
    groups: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for result in results:
        groups[result.get("label", "")][result["case"]].append(result)

    def totals(runs: list[dict]) -> dict[str, Any]:
        counts = Counter()
        for result in runs:
            counts.update({outcome: result["outcomes"].get(outcome, 0) for outcome in OUTCOMES})
        claims = sum(len(result["claims"]) for result in runs)
        stage_runs: dict[str, list[float]] = defaultdict(list)
        for result in runs:
            for stage, seconds in result.get("stageSeconds", {}).items():
                stage_runs[stage].append(seconds)
        return {"runs": len(runs), "claims": claims, **{outcome: counts[outcome] for outcome in OUTCOMES},
                "verifiedShare": round(counts["verified"] / claims, 3) if claims else None,
                "lessons": dict(Counter(result.get("lesson") or result["status"] for result in runs)),
                "beatsBuilt": sum(result.get("beatsBuilt", 0) for result in runs),
                "beatsPlanned": sum(result.get("beatsPlanned", result.get("beats", 0)) for result in runs),
                "seconds": [result["seconds"] for result in runs],
                "stageSeconds": {stage: values for stage, values in stage_runs.items()}}

    return {label: {"all": totals([run for runs in cases.values() for run in runs]),
                    **{case: totals(runs) for case, runs in cases.items()}}
            for label, cases in groups.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", help="case id from the dataset")
    parser.add_argument("--out", type=Path, required=True, help="JSON lines file the results are appended to")
    parser.add_argument("--label", default="", help="label for this run, e.g. baseline")
    parser.add_argument("--summary", action="store_true", help="summarize the recorded runs instead of running a case")
    args = parser.parse_args()
    if args.summary:
        results = [json.loads(line) for line in args.out.read_text(encoding="utf-8").splitlines() if line.strip()]
        print(json.dumps(summarize(results), indent=2))
        return
    cases = {case["id"]: case for case in json.loads(DATASET.read_text(encoding="utf-8"))["cases"]}
    if args.case not in cases:
        parser.error(f"--case must be one of: {', '.join(cases)}")
    with TemporaryDirectory(prefix="m2m-bench-") as data_dir:
        os.environ["MANIM_STUDIO_DATA_DIR"] = data_dir
        os.environ.setdefault("MANIM_STUDIO_PIPELINE_VISION", "off")  # claims settle without vision; keeps runs short
        result = {"label": args.label, **run_case(cases[args.case])}
    with args.out.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps({key: result[key] for key in ("case", "status", "seconds", "beatsBuilt", "beatsPlanned", "lesson",
                                                   "outcomes", "stageSeconds")}))
    for claim in result["claims"]:
        print(f"  [{claim['outcome']:11}] {claim['id']} ({claim['kind']}): {claim['statement'][:90]} | check {claim['checkNodeId']}")


if __name__ == "__main__":
    main()
