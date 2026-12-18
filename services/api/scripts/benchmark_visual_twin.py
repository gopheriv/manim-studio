"""Time visual preflight on the example corpus and a 32-second narrated table lesson.

Run with the API's Python interpreter. To compare revisions, run the same script
against each checkout's API via --api-root; compare the report digests as well as
the median ms/run. This measures run_twin only, not Manim video export.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import timeit
from pathlib import Path


def table_scene():
    nodes, edges, timeline = [], [], []
    for i in range(16):
        row, col = divmod(i, 4)
        label, write = f"v{i}", f"w{i}"
        nodes.append({"id": label, "componentId": "typography.text", "parameters": {
            "x": (col - 1.5) * 2, "y": (1.5 - row) * 1.2, "font_size": 36,
            "text": f"{row+1} x {col+1} = {(row+1)*(col+1)}"}})
        nodes.append({"id": write, "componentId": "animation.write"})
        edges.append({"id": f"e-{write}", "source": label, "target": write,
                      "sourceHandle": "object", "targetHandle": "object"})
        timeline.append({"nodeId": write, "start": i * 2, "duration": 2})
    return {"graph": {"nodes": nodes, "edges": edges}, "timeline": timeline}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--batches", type=int, default=9)
    parser.add_argument("--iterations", type=int, default=20)
    args = parser.parse_args()
    if min(args.batches, args.iterations) < 1:
        parser.error("batches and iterations must be positive")
    root = args.api_root.resolve()
    sys.path.insert(0, str(root))
    from app.ir import migrate_editor_scene
    from app.pipeline.visual_twin import run_twin
    from app.schemas import GraphRequest

    def ir(data):
        request = GraphRequest.model_validate({k: data[k] for k in ("graph", "timeline", "scene") if k in data})
        result = migrate_editor_scene(request.graph, request.timeline, request.scene)
        if result.ir is None:
            raise ValueError(result.issues)
        return result.ir

    examples = sorted((root.parents[1] / "examples").glob("*.json"))
    if not examples:
        raise ValueError("No example scenes found")
    for name, scenes in (("4x4 table", [ir(table_scene())]),
                         ("examples", [ir(json.loads(p.read_text(encoding="utf-8"))) for p in examples])):
        def run(scenes=scenes):
            return [run_twin(scene) for scene in scenes]

        reports = run()
        digest = hashlib.sha256("".join(r.model_dump_json(by_alias=True) for r in reports).encode()).hexdigest()
        seconds = timeit.repeat(run, repeat=args.batches, number=args.iterations)
        print(f"{name}: {len(scenes)} scene(s), {sum(r.samples for r in reports)} samples, "
              f"{1000 * statistics.median(seconds) / args.iterations:.3f} ms/run, sha256={digest}")


if __name__ == "__main__":
    main()
