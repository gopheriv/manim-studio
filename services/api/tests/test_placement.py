"""A placed block is in the same place in the compiled scene and in Fast geometry, and unplaced scenes do not change."""
from __future__ import annotations

import pytest

from app.compiler import compile_analysis
from app.ir import AnimationSceneIR, migrate_editor_scene, validate_imported_ir
from app.placement import PLACE_PREAMBLE
from app.scene_evaluator import evaluate_scene
from app.schemas import NodeGraph, SceneConfig, TimelineEvent

PLACED = {"position": [2, -1], "rotation": 30, "scale": 1.5, "pivot": "bottom_left"}


def scene(component: str, placement: dict | None = PLACED, extra: tuple[dict, ...] = (), parameters: dict | None = None):
    graph = NodeGraph.model_validate({
        "nodes": [{"id": "it", "componentId": component, "parameters": parameters or {}, **({"placement": placement} if placement else {})},
                  {"id": "show", "componentId": "animation.create"}, *(item["node"] for item in extra)],
        "edges": [{"id": "e", "source": "it", "sourceHandle": "object", "target": "show", "targetHandle": "object"},
                  *(item["edge"] for item in extra)]})
    later = [TimelineEvent(id=item["node"]["id"], nodeId=item["node"]["id"], start=1, duration=1)
             for item in extra if item["node"]["componentId"].startswith("animation.")]
    return migrate_editor_scene(graph, [TimelineEvent(id="s", nodeId="show", start=0, duration=1), *later], SceneConfig())


@pytest.mark.parametrize("component", ["geometry.circle", "geometry.rectangle", "geometry.square", "geometry.triangle", "geometry.star",
                                       "geometry.arc", "geometry.line", "geometry.regular_polygon", "geometry.ellipse"])
def test_fast_geometry_places_a_block_where_manim_does(component):
    manim = pytest.importorskip("manim")
    analysis = scene(component)
    assert analysis.ir is not None, analysis.validation.issues
    code = compile_analysis(analysis).code
    line = next(line.strip() for line in code.splitlines() if "= _place(" in line)
    space = dict(vars(manim))
    exec("import numpy as np\n" + code[code.index("def _place("):code.index("class GeneratedScene")], space)  # noqa: S102
    exec(line, space)  # noqa: S102
    drawn = space[line.split(" = ")[0]]
    left, bottom, right, top = next(item for item in evaluate_scene(analysis.ir, 1).objects if item.node_id == "it").bounds
    # Manim measures a curve by its anchors only, so the drawn curve itself is measured here.
    points = [point for part in drawn.family_members_with_points() for curve in range(part.get_num_curves())
              for point in map(part.get_nth_curve_function(curve), (0, .125, .25, .375, .5, .625, .75, .875, 1))]
    corners = [tuple(pick(point[axis] for point in points) for axis in (0, 1)) for pick in (min, max)]
    assert (left, bottom) == pytest.approx(corners[0], abs=.03)
    assert (right, top) == pytest.approx(corners[1], abs=.03)


def test_the_transform_maps_the_block_s_own_points_to_the_scene():
    item = evaluate_scene(scene("geometry.circle", {"position": [3, 1], "scale": 2}).ir, 1).objects[0]
    assert item.transform == pytest.approx((2, 0, 0, 2, 3, 1))
    assert item.position == pytest.approx((3, 1))


def test_a_graph_follows_its_placed_axes():
    graph = NodeGraph.model_validate({
        "nodes": [{"id": "axes", "componentId": "geometry.axes", "placement": {"position": [2, 1], "scale": .5}},
                  {"id": "t", "componentId": "reactive.scalar_tracker", "parameters": {"value": 0}},
                  {"id": "dot", "componentId": "reactive.point_on_graph", "parameters": {"expression": "0"}},
                  {"id": "show", "componentId": "animation.fade_in"}],
        "edges": [{"id": "1", "source": "axes", "sourceHandle": "object", "target": "dot", "targetHandle": "axes"},
                  {"id": "2", "source": "t", "sourceHandle": "tracker", "target": "dot", "targetHandle": "tracker"},
                  {"id": "3", "source": "dot", "sourceHandle": "object", "target": "show", "targetHandle": "object"}]})
    ir = migrate_editor_scene(graph, [TimelineEvent(id="s", nodeId="show", start=0, duration=1)], SceneConfig()).ir
    parameters = next(node.parameters for node in ir.nodes if node.id == "axes")
    middle = (parameters["x_max"] + parameters["x_min"]) / 2, (parameters["y_max"] + parameters["y_min"]) / 2
    scale = .5 * parameters["x_length"] / (parameters["x_max"] - parameters["x_min"]), .5 * parameters["y_length"] / (parameters["y_max"] - parameters["y_min"])
    # Manim puts the bounding box of the drawn axes, ticks and tips included, at the position; that differs by the tips.
    assert next(item for item in evaluate_scene(ir, 1).objects if item.node_id == "dot").position == pytest.approx(
        (2 - middle[0] * scale[0], 1 - middle[1] * scale[1]), abs=.12)


def test_an_unplaced_block_leaves_no_trace_and_a_placed_one_round_trips():
    plain, placed = scene("geometry.circle", None).ir, scene("geometry.circle").ir
    assert b"placement" not in plain.canonical_bytes() and "_place" not in compile_analysis(scene("geometry.circle", None)).code
    restored = AnimationSceneIR.model_validate_json(placed.canonical_bytes())
    assert restored.canonical_bytes() == placed.canonical_bytes()
    assert validate_imported_ir(restored).ir.digest() == placed.digest() != plain.digest()


def test_the_stage_learns_where_the_pivot_is_before_and_after_the_animations():
    move = {"node": {"id": "move", "componentId": "animation.shift", "parameters": {"x": 1, "y": 0}},
            "edge": {"id": "m", "source": "it", "sourceHandle": "object", "target": "move", "targetHandle": "object"}}
    ir = scene("geometry.square", {"position": [2, 1], "pivot": "left"}, extra=(move,)).ir
    item = next(item for item in evaluate_scene(ir, 2).objects if item.node_id == "it")
    assert item.pivot == pytest.approx((2, 1)) and item.pivot_now == pytest.approx((3, 1))
    assert item.bounds[0] == pytest.approx(item.pivot_now[0])
    assert evaluate_scene(scene("geometry.square", None).ir, 1).objects[0].pivot == pytest.approx((0, 0))


def test_a_graph_on_axes_cannot_be_placed_by_itself_but_one_without_can():
    axes = {"node": {"id": "axes", "componentId": "geometry.axes"}, "edge": {"id": "a", "source": "axes", "sourceHandle": "object", "target": "it", "targetHandle": "axes"}}
    assert scene("geometry.function_graph").ir is not None
    assert [issue.code for issue in scene("geometry.function_graph", extra=(axes,)).validation.issues] == ["placement.not_free"]


def test_a_block_that_belongs_to_another_cannot_be_placed():
    axes = {"node": {"id": "axes", "componentId": "geometry.axes"}, "edge": {"id": "a", "source": "axes", "sourceHandle": "object", "target": "it", "targetHandle": "axes"}}
    analysis = scene("statistics.histogram", extra=(axes,))
    assert ("placement.not_free", "it") in [(issue.code, issue.node_id) for issue in analysis.validation.issues]
    assert "placement.not_free" in [issue.code for issue in scene("three_d.axes").validation.issues]


def test_the_helper_places_objects_of_both_renderers_alike():
    """Manim's OpenGL objects lack some methods of the Cairo ones, so the generated helper may only use what both have."""
    import numpy as np
    from manim import DEGREES, VMobject
    from manim.mobject.opengl.opengl_vectorized_mobject import OpenGLVMobject

    space: dict = {"np": np, "DEGREES": DEGREES}
    exec(PLACE_PREAMBLE, space)
    corners = [np.array(point, dtype=float) for point in ((0, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0), (0, 0, 0))]
    for pivot, position, expected in (((0, 0, 0), (4, 2), (4, 2)), ((-1, -1, 0), (4, 2), (3.5, 3)), ((0, 0, 0), None, (1, .5))):
        for kind in (VMobject, OpenGLVMobject):
            shape = kind()
            shape.set_points_as_corners(corners)
            assert np.allclose(space["_place"](shape, position, 90, 1, pivot).get_center()[:2], expected), (kind, pivot)
