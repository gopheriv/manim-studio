"""Benchmark 24 sequential ASGI requests vs the identical bounded read-ahead workload.

From services/api, run its Python with scripts/benchmark_stage_evaluation.py.
Use --api-root PATH/TO/services/api to exercise the same script against a baseline
checkout; compare frame_signature across revisions. No render, network or DB job.
"""
from __future__ import annotations

import argparse
import asyncio
import cProfile
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--trials", type=int, default=7)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    api = args.api_root.resolve()
    sys.path.insert(0, str(api))
    from app import expression_values
    from app.main import app
    from app.routers import graphs
    from app.schemas import PreviewFrameRequest

    example = json.loads((api.parents[1] / "examples/reactive_trace_an_orbit.json").read_text(encoding="utf-8"))
    data = {key: example[key] for key in ("graph", "timeline", "scene")}
    times = [i / 24 for i in range(12, 36)]
    requests = [PreviewFrameRequest.model_validate({**data, "time": t}) for t in times]

    def reset():
        # Each trial measures a fresh preparation followed by playback, not warmed response lookups.
        plans = getattr(graphs, "_evaluation_cache", None)
        if plans is not None:
            plans.clear()
        parser_cache = getattr(expression_values, "_parsed_expression", None)
        if parser_cache is not None:
            parser_cache.cache_clear()

    def direct():
        return [graphs.evaluate_graph(request) for request in requests]

    direct()
    elapsed = []
    for _ in range(args.trials):
        reset()
        start = time.perf_counter()
        direct()
        elapsed.append(1000 * (time.perf_counter() - start))
    print(f"direct route, 24 frames: {statistics.median(elapsed):.3f} ms")
    reset()
    profile = cProfile.Profile()
    values = profile.runcall(direct)
    for stat in profile.getstats():
        if isinstance(stat.code, str):
            continue
        if stat.code.co_name in {"migrate_editor_scene", "sample_object_center"} or (
            stat.code.co_name == "parse_expression" and Path(stat.code.co_filename).name == "safe_expression.py"
        ):
            print(f"{Path(stat.code.co_filename).name}:{stat.code.co_name}: {stat.callcount} calls")
    signature = hashlib.sha256("".join(v.model_dump_json(by_alias=True) for v in values).encode()).hexdigest()
    print("frame_signature", signature)

    async def http():
        # Exercise application middleware, route, response serialization and client-side JSON decoding.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            async def run(batch):
                output = []
                groups = [times[i:i+8] for i in range(0, len(times), 8)] if batch else [[t] for t in times]
                for group in groups:
                    path, sample = ("evaluate-batch", {"times": group}) if batch else ("evaluate", {"time": group[0]})
                    response = await client.post(f"/api/graphs/{path}", json={**data, **sample})
                    response.raise_for_status()
                    document = response.json()
                    output.extend(document["frames"] if batch else [document])
                return output

            singles = None
            for batch in (False, True):
                if batch and not hasattr(graphs, "evaluate_graph_batch"):
                    continue
                await run(batch)
                elapsed = []
                for _ in range(args.trials):
                    reset()
                    start = time.perf_counter()
                    output = await run(batch)
                    elapsed.append(1000 * (time.perf_counter() - start))
                print(f"HTTP {'3 batches' if batch else '24 singles'}, POST+decode: {statistics.median(elapsed):.3f} ms")
                if not batch:
                    singles = output
                elif output != singles:
                    raise ValueError("Batch/single frame outputs differ")

    asyncio.run(http())


if __name__ == "__main__":
    main()
