"""Parameters that follow trackers and other blocks do the same in the compiled scene and in Fast geometry."""
from __future__ import annotations

import pytest

from app.bindings import all_bindable, binding_code
from app.bypass import bypassed_nodes
from app.compiler import compile_analysis
from app.ir import AnimationSceneIR, migrate_editor_scene, validate_imported_ir
from app.pipeline.visual_twin import run_twin
from app.registry import COMPONENT_BY_ID
from app.scene_evaluator import evaluate_scene
from app.schemas import NodeGraph, ParameterBinding, SceneConfig, TimelineEvent


def follow(expression: str, colors: list[str] | None = None, **sources: str | tuple[str, str]) -> dict:
    named = {name: {"nodeId": source, "property": "value"} if isinstance(source, str) else {"nodeId": source[0], "property": source[1]}
             for name, source in sources.items()}
    return {"expression": expression, "sources": named, **({"colors": colors} if colors else {})}


def scene(blocks: list[dict], wires: list[tuple[str, str]] = (), events: list[tuple[str, float, float]] = ()):
    """`wires` are "node.port" pairs. A tracker `t` goes from 0 to 2 between seconds 1 and 3."""
    nodes = [{"id": "t", "componentId": "reactive.scalar_tracker", "parameters": {"value": 0}},
             {"id": "run", "componentId": "animation.animate_tracker", "parameters": {"target_value": 2}}, *blocks]
    edges = [("t.tracker", "run.tracker"), *wires]
    graph = NodeGraph.model_validate({"nodes": nodes, "edges": [
        {"id": f"e{index}", "source": a.split(".")[0], "sourceHandle": a.split(".")[1], "target": b.split(".")[0], "targetHandle": b.split(".")[1]}
        for index, (a, b) in enumerate(edges)]})
    timeline = [("run", 1, 2), *events]
    return migrate_editor_scene(graph, [TimelineEvent(id=f"v{index}", nodeId=node, start=start, duration=duration, easing="linear")
                                        for index, (node, start, duration) in enumerate(timeline)], SceneConfig())


def show(node: str, start: float = 0) -> tuple[dict, tuple[str, str], tuple[str, float, float]]:
    return {"id": f"show_{node}", "componentId": "animation.fade_in"}, (f"{node}.object", f"show_{node}.object"), (f"show_{node}", start, .5)


def shown(blocks: list[dict], wires: list[tuple[str, str]] = (), starts: dict[str, float] | None = None, hidden: tuple[str, ...] = ()):
    extra = [show(item["id"], (starts or {}).get(item["id"], 0)) for item in blocks if item["id"] not in hidden]
    return scene([*blocks, *(item[0] for item in extra)], [*wires, *(item[1] for item in extra)], [item[2] for item in extra])


def codes(analysis) -> list[tuple[str, str | None]]:
    return [(issue.code, issue.node_id) for issue in analysis.validation.issues]


def in_manim(analysis, tmp_path) -> list[tuple[float, float, float, float]]:
    """The boxes of the objects that are on screen when ManimCE has played the scene."""
    manim = pytest.importorskip("manim")
    space: dict = {}
    with manim.tempconfig({"dry_run": True, "media_dir": str(tmp_path), "frame_rate": 10, "pixel_width": 160, "pixel_height": 90,
                           "verbosity": "ERROR", "progress_bar": "none"}):
        code = "\n".join(line for line in compile_analysis(analysis).code.splitlines() if not line.startswith("config."))
        exec(code, space)  # noqa: S102
        played = space["GeneratedScene"]()
        played.render()
    return [(float(item.get_left()[0]), float(item.get_bottom()[1]), float(item.get_right()[0]), float(item.get_top()[1]))
            for item in played.mobjects if item.family_members_with_points() and not isinstance(item, manim.ValueTracker)]


CIRCLE = {"id": "c", "componentId": "geometry.circle", "bindings": {"radius": follow("1 + 0.5*t", t="t")}}
CASES = {
    "a number": ([CIRCLE], ()),
    "a point": ([{"id": "l", "componentId": "geometry.line", "bindings": {"end[0]": follow("t + 1", t="t"), "end[1]": follow("t**2 / 2", t="t")}}], ()),
    "a dot that only moves": ([{"id": "d", "componentId": "geometry.dot", "bindings": {"x": follow("3*cos(t)", t="t"), "y": follow("3*sin(t)", t="t")}}], ()),
    "a block's edge": ([CIRCLE, {"id": "d", "componentId": "geometry.dot", "bindings": {"x": follow("a", a=("c", "right")), "y": follow("h/2", h=("c", "height"))}}], ()),
    "a chain": ([CIRCLE, {"id": "s", "componentId": "geometry.square", "bindings": {"side": follow("w", w=("c", "width"))}},
                 {"id": "d", "componentId": "geometry.dot", "bindings": {"y": follow("0 - e", e=("s", "top"))}}], ()),
    "outside the limits": ([{"id": "c", "componentId": "geometry.circle", "bindings": {"radius": follow("t - 50", t="t")}}], ()),
    "with a placement": ([{**CIRCLE, "placement": {"position": [2, 1], "scale": .5, "pivot": "left"}}], ()),
}


@pytest.mark.parametrize("name", CASES)
def test_a_bound_block_ends_where_fast_geometry_shows_it(name, tmp_path):
    analysis = shown(*CASES[name])
    assert analysis.ir is not None, analysis.validation.issues
    fast = evaluate_scene(analysis.ir, 3)
    assert not fast.warnings
    boxes = sorted(item.bounds for item in fast.objects if item.visible)
    manim = sorted(in_manim(analysis, tmp_path))
    assert len(boxes) == len(manim)
    for ours, theirs in zip(boxes, manim, strict=True):
        assert ours == pytest.approx(theirs, abs=.02)


def test_a_block_that_appears_late_has_caught_up(tmp_path):
    analysis = shown([CIRCLE], starts={"c": 3})
    lines = [line.strip() for line in compile_analysis(analysis).code.splitlines()]
    assert lines.index("obj_c.update()") < next(index for index, line in enumerate(lines) if "FadeIn" in line)
    assert in_manim(analysis, tmp_path)[0][2] == pytest.approx(2, abs=.01)


def test_the_value_changes_over_time_and_does_not_depend_on_the_order_of_the_frames():
    ir = shown([CIRCLE]).ir
    width = lambda time: next(item.bounds[2] for item in evaluate_scene(ir, time).objects if item.node_id == "c")  # noqa: E731
    assert [width(time) for time in (3, .5, 2, 2.5, 2)] == pytest.approx([2, 1, 1.5, 1.75, 1.5])


def test_what_is_built_from_a_bound_block_follows_it(tmp_path):
    box = {"id": "box", "componentId": "geometry.surrounding_rectangle"}
    port = COMPONENT_BY_ID["geometry.surrounding_rectangle"]["inputs"][0]["id"]
    analysis = shown([CIRCLE, box], [("c.object", f"box.{port}")])
    assert analysis.ir is not None, analysis.validation.issues
    boxes = sorted(in_manim(analysis, tmp_path))
    assert boxes[0][2] > 2 and boxes[1][2] == pytest.approx(2, abs=.01)


def test_a_color_mixes_two_colors():
    ir = shown([{"id": "c", "componentId": "geometry.circle", "bindings": {"color": follow("t/2", ["#000000", "#ffffff"], t="t")}}]).ir
    colors = [next(item.color for item in evaluate_scene(ir, time).objects if item.node_id == "c").lower() for time in (1, 2, 3)]
    assert colors[0] == "#000000" and colors[2] == "#ffffff" and colors[1] not in (colors[0], colors[2])


@pytest.mark.parametrize(("bindings", "code"), [
    ({"radius": follow("t", t="gone")}, "binding.source"),
    ({"radius": follow("t", t=("t", "width"))}, "binding.source"),
    ({"radius": follow("c", c="other")}, "binding.source"),
    ({"radius": follow("t + z", t="t")}, "binding.expression"),
    ({"radius": follow("__import__('os')", t="t")}, "binding.expression"),
    ({"radius": follow("t.real", t="t")}, "binding.expression"),
    ({"radius": follow("sin", sin="t")}, "binding.expression"),
    ({"color": follow("t", t="t")}, "binding.colors"),
    ({"nothing": follow("t", t="t")}, "binding.parameter"),
])
def test_a_binding_that_cannot_work_names_the_block(bindings, code):
    analysis = shown([{"id": "c", "componentId": "geometry.circle", "bindings": bindings}, {"id": "other", "componentId": "geometry.square"}])
    assert analysis.ir is None and (code, "c") in codes(analysis)


def test_blocks_cannot_follow_each_other_in_a_circle():
    a = {"id": "a", "componentId": "geometry.circle", "bindings": {"radius": follow("w", w=("b", "width"))}}
    b = {"id": "b", "componentId": "geometry.square", "bindings": {"side": follow("w", w=("a", "width"))}}
    assert "graph.cycle" in [code for code, _ in codes(shown([a, b]))]


def test_a_bound_block_cannot_be_moved_by_an_animation():
    blocks, wires, events = zip(show("c"), strict=True)
    analysis = scene([CIRCLE, *blocks, {"id": "move", "componentId": "animation.shift"}], [*wires, ("c.object", "move.object")], [*events, ("move", 3, 1)])
    assert ("binding.moved", "move") in codes(analysis)


def test_muting_the_source_takes_the_block_along():
    graph = NodeGraph.model_validate({"nodes": [{"id": "t", "componentId": "reactive.scalar_tracker", "bypass": "mute"}, CIRCLE,
                                                {"id": "s", "componentId": "geometry.square"}], "edges": []})
    assert bypassed_nodes(graph) == {"t", "c"}
    solo = NodeGraph.model_validate({"nodes": [{"id": "t", "componentId": "reactive.scalar_tracker"}, {**CIRCLE, "bypass": "solo"},
                                               {"id": "s", "componentId": "geometry.square"}], "edges": []})
    assert bypassed_nodes(solo) == {"s"}


def test_scenes_without_bindings_do_not_change_and_others_round_trip():
    plain, bound = shown([{"id": "c", "componentId": "geometry.circle"}]), shown([CIRCLE])
    assert b"bindings" not in plain.ir.canonical_bytes() and "_live" not in compile_analysis(plain).code
    restored = AnimationSceneIR.model_validate_json(bound.ir.canonical_bytes())
    assert restored.canonical_bytes() == bound.ir.canonical_bytes()
    assert validate_imported_ir(restored).ir.digest() == bound.ir.digest() != plain.ir.digest()


def test_the_layout_check_says_that_a_bound_block_needs_a_frame():
    assert "expression" in " ".join(gap.reason for gap in run_twin(shown([CIRCLE]).ir).gaps)


def test_every_bindable_parameter_compiles_to_python():
    binding = ParameterBinding.model_validate(follow("1 + 0.5*sin(t)", ["#000000", "#ffffff"], t="t"))
    count = 0
    for component_id, keys in all_bindable().items():
        for key in keys:
            compile(binding_code(binding, COMPONENT_BY_ID[component_id], key, lambda _node: "obj_t"), "binding", "eval")
            count += 1
    assert count > 400
