"""Coverage benchmark across all bundled studio examples for Fast Geometry evaluation."""
from __future__ import annotations

import json
import math
from pathlib import Path

from catalog_fixture_utils import object_fixture

from app.ir import migrate_editor_scene
from app.registry import COMPONENTS
from app.scene_evaluator import evaluate_scene
from app.schemas import GraphRequest

EXAMPLES_DIR = Path(__file__).resolve().parents[3] / "examples"


def _load_example(path: Path) -> GraphRequest:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return GraphRequest.model_validate({
        "graph": raw["graph"],
        "timeline": raw["timeline"],
        "scene": raw["scene"],
    })


def test_every_block_can_be_evaluated_without_losing_the_scene() -> None:
    """A block that Fast geometry cannot draw is reported by a warning; it never stops the picture of the other blocks."""
    evaluated = 0
    for component in COMPONENTS:
        if component["executionBehavior"] != "object":
            continue
        try:
            fixture = object_fixture(component)
        except (KeyError, StopIteration, ValueError):
            continue  # Values and trackers have no picture of their own.
        ir = migrate_editor_scene(*fixture).ir
        if ir is None:
            continue
        for time in (0.0, 0.4, 1.0):
            state = evaluate_scene(ir, time)
            assert state.objects or state.warnings, component["id"]
        evaluated += 1
    assert evaluated > 100


def test_the_area_under_a_curve_follows_its_tracker() -> None:
    component = next(item for item in COMPONENTS if item["kind"] == "binding_area_under_curve")
    ir = migrate_editor_scene(*object_fixture(component)).ir
    assert ir is not None
    state = evaluate_scene(ir, 0.5)
    area = next(item for item in state.objects if item.node_id == "result")
    assert not state.warnings
    assert area.visible and area.closed and len(area.paths[0]) == 67


def test_bundled_examples_fast_geometry_coverage_benchmark() -> None:
    example_paths = sorted(EXAMPLES_DIR.glob("*.json"))
    assert len(example_paths) == 20, f"Expected 20 bundled examples, found {len(example_paths)}."

    fully_supported: list[str] = []
    partial_supported: list[str] = []
    unsupported: list[str] = []

    for path in example_paths:
        request = _load_example(path)
        analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
        assert analysis.ir is not None, f"{path.name} failed IR migration: {analysis.validation.issues}"
        ir = analysis.ir

        opening = evaluate_scene(ir, 0.0)
        midpoint = evaluate_scene(ir, opening.duration / 2.0)
        ending = evaluate_scene(ir, opening.duration)
        samples = (opening, midpoint, ending)

        for state in samples:
            expected_partial = bool(state.warnings) and any(obj.fidelity != "unavailable" for obj in state.objects)
            assert state.partial is expected_partial, f"{path.name} partial mismatch at t={state.time}"
            assert state.supported is (not state.warnings), f"{path.name} supported mismatch at t={state.time}"
            for obj in state.objects:
                assert obj.fidelity in {"exact", "approximate", "frozen", "unavailable"}
                assert all(math.isfinite(coord) for coord in obj.bounds), f"{path.name}:{obj.node_id} non-finite bounds"
                assert all(math.isfinite(coord) for coord in obj.position), f"{path.name}:{obj.node_id} non-finite position"

        if all(state.supported for state in samples):
            fully_supported.append(path.name)
            assert any(obj.visible for obj in ending.objects), f"{path.name} rendered no visible objects at end"
        elif any(state.partial for state in samples):
            partial_supported.append(path.name)
        else:
            unsupported.append(path.name)

    covered = len(fully_supported) + len(partial_supported)
    assert covered >= 12, (
        f"Expected >= 12/20 covered examples; got full={len(fully_supported)}, "
        f"partial={len(partial_supported)}, unsupported={unsupported}"
    )
    assert len(fully_supported) >= 15, (
        f"Expected >= 15/20 fully supported examples; got {len(fully_supported)}/20: "
        f"partial={partial_supported}, unsupported={unsupported}"
    )
    # The 3D example is shown as a wire model through the camera of the scene.
    assert unsupported == []
    assert len(fully_supported) == 20
    assert len(partial_supported) == 0


def test_traced_orbit_example_is_deterministic_and_seek_direction_independent() -> None:
    request = _load_example(EXAMPLES_DIR / "reactive_trace_an_orbit.json")
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    assert analysis.ir is not None
    ir = analysis.ir

    mid_time = 1.5
    cold_mid = evaluate_scene(ir, mid_time)
    end_state = evaluate_scene(ir, cold_mid.duration)
    start_state = evaluate_scene(ir, 0.0)
    rewound_mid = evaluate_scene(ir, mid_time)

    assert cold_mid.supported and end_state.supported and start_state.supported and rewound_mid.supported
    cold_trail = next(obj for obj in cold_mid.objects if obj.node_id == "trail")
    rewound_trail = next(obj for obj in rewound_mid.objects if obj.node_id == "trail")
    end_trail = next(obj for obj in end_state.objects if obj.node_id == "trail")
    assert cold_trail.paths == rewound_trail.paths
    assert len(end_trail.paths[0]) > 50


def test_staggered_reveals_example_preserves_lagged_start_order() -> None:
    request = _load_example(EXAMPLES_DIR / "animation_stagger_two_reveals.json")
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    assert analysis.ir is not None
    ir = analysis.ir

    early = evaluate_scene(ir, 0.3)
    assert early.supported
    early_by_id = {obj.node_id: obj for obj in early.objects}
    assert early_by_id["left"].visible and early_by_id["left"].fill_opacity > 0.0
    assert not early_by_id["right"].visible

    late = evaluate_scene(ir, 2.0)
    assert late.supported
    late_by_id = {obj.node_id: obj for obj in late.objects}
    assert late_by_id["left"].visible and late_by_id["right"].visible
