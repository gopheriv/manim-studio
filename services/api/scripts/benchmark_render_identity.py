"""Measure real render dependency capture (not rendering or seeking).

From the repo: uv run --directory services/api python -B scripts/benchmark_render_identity.py
For independently cold component measurements run again with --components.
Cold means first call in this process, not an OS disk cache flush. Compare the same
script, dependencies, inputs and machine on the base and on the candidate.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import render_identity as identity
from app import resource_fingerprints as resources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=7, help="warm samples per measurement")
    parser.add_argument("--components", action="store_true", help="time components instead of the whole capture")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    metrics = {}

    def measure(name, function):
        times = []
        for _ in range(1 + args.samples):
            start = perf_counter_ns()
            result = function()
            times.append((perf_counter_ns() - start) / 1e6)
        metrics[name] = {"firstMs": times[0], "warmMedianMs": median(times[1:]), "warmSamplesMs": times[1:]}
        return result

    if args.components:
        measure("compiler_version", identity.compiler_version)
        env = identity.renderer_environment()
        for name in ("ffmpeg", "ffprobe"):
            path = shutil.which(name, path=env.get("PATH"))
            if not path:
                raise RuntimeError(f"{name} must be installed for this benchmark.")

            def tool(executable=Path(path), tool_name=name):
                if hasattr(identity, "_tool_identity"):
                    return identity._tool_identity(tool_name, "-version", env)
                return identity._run_tool(tool_name, ["-version"], env).splitlines()[0], resources.content_hash(executable)

            measure(name, tool)
        spec = importlib.util.find_spec("manim")
        if spec is None or not spec.origin:
            raise RuntimeError("Manim must be installed for this benchmark.")
        root = Path(spec.origin).parent
        measure("manimResources", lambda: resources.resource_group((root,), suffixes=frozenset({".py", ".cfg", ".json", ".j2"})))
    else:
        capture = measure("capture_environment_square", lambda: identity.capture_environment("Square()"))
        if not capture.cacheable:
            raise RuntimeError(f"Incomplete dependency inventory: {capture.findings}")
    print(json.dumps({"os": platform.system(), "python": platform.python_version(), "metrics": metrics}, indent=2))


if __name__ == "__main__":
    main()
