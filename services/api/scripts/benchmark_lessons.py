"""Measure how many storyboard claims a live AI lesson verifies.

Runs one case of ``tests/fixtures/lesson_eval.json`` through the real pipeline endpoint (in process, with the configured
model provider), records each claim's outcome, and appends the result to a JSON lines file. ``--summary`` reports the
share of claims verified, disproved, not checked and skipped across the recorded runs.

    MANIM_STUDIO_LLM_PROVIDER=codex python scripts/benchmark_lessons.py --case derivative_x2 --out results.jsonl --label baseline
    python scripts/benchmark_lessons.py --summary --out results.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

API_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(API_ROOT))

DATASET = API_ROOT / "tests" / "fixtures" / "lesson_eval.json"
ACTIVE = {"created", "storyboarding", "lowering", "retrieving", "proposing", "validating", "repairing", "simulating",
          "rendering_preview", "inspecting"}
OUTCOMES = ("verified", "disproved", "unsupported", "skipped")


def run_case(case: dict, *, timeout: float = 1500) -> dict:
    """Run one lesson through POST /api/ai/pipeline-runs and return its claim outcomes."""
    from fastapi.testclient import TestClient

    from app.main import app

    started = time.monotonic()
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
    pipeline = run.get("pipeline") or {}
    claims = [{"beat": beat["id"], **{key: claim.get(key) for key in ("id", "kind", "statement", "checkNodeId", "outcome", "detail")}}
              for beat in pipeline.get("beats", []) for claim in beat.get("claims", [])]
    beats = pipeline.get("beats", [])
    return {
        "case": case["id"], "status": run["status"], "failureStatus": run.get("failureStatus"),
        "seconds": round(time.monotonic() - started), "error": pipeline.get("error"),
        "beats": len(beats), "beatsBuilt": sum(beat.get("status") == "lowered" for beat in beats),
        "lesson": (pipeline.get("lesson") or {}).get("status"), "claims": claims,
        "outcomes": dict(Counter(claim["outcome"] for claim in claims)),
    }


def summarize(results: list[dict]) -> dict:
    by_label: dict[str, Counter] = defaultdict(Counter)
    runs: Counter = Counter()
    for result in results:
        label = result.get("label", "")
        runs[label] += 1
        by_label[label].update({outcome: result["outcomes"].get(outcome, 0) for outcome in OUTCOMES})
        by_label[label]["claims"] += len(result["claims"])
    return {label: {"runs": runs[label], "claims": counts["claims"],
                    **{outcome: counts[outcome] for outcome in OUTCOMES},
                    "verifiedShare": round(counts["verified"] / counts["claims"], 3) if counts["claims"] else None}
            for label, counts in by_label.items()}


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
    with TemporaryDirectory(prefix="lesson-benchmark-") as data_dir:
        os.environ["MANIM_STUDIO_DATA_DIR"] = data_dir
        os.environ.setdefault("MANIM_STUDIO_PIPELINE_VISION", "off")  # claims settle without vision; keeps runs short
        result = {"label": args.label, **run_case(cases[args.case])}
    with args.out.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps({key: result[key] for key in ("case", "status", "seconds", "beatsBuilt", "beats", "lesson", "outcomes")}))
    for claim in result["claims"]:
        print(f"  [{claim['outcome']:11}] {claim['id']} ({claim['kind']}): {claim['statement'][:90]} | check {claim['checkNodeId']}")


if __name__ == "__main__":
    main()
