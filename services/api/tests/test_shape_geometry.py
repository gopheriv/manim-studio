"""Every shape Fast geometry works out by itself is where ManimCE draws the same block."""
from __future__ import annotations

import math

import pytest

from app.compilation.analysis import lower_scene
from app.compilation.emitters import _object_expression
from app.compilation.ir_models import _var
from app.ir import migrate_editor_scene
from app.registry import COMPONENT_BY_ID
from app.scene_evaluator import evaluate_scene
from app.schemas import NodeGraph, SceneConfig
from app.shape_geometry import DERIVED_SHAPES

manim = pytest.importorskip("manim")
BY_KIND = {item["kind"]: item["id"] for item in COMPONENT_BY_ID.values() if item["kind"] in DERIVED_SHAPES}
VARIANTS = {
    "layout_arrange": [{"direction": "down"}, {"direction": "upper_left", "buff": .5}],
    "layout_arrange_grid": [{"rows": 1, "cols": 2, "buff_x": 1}, {"rows": 2, "cols": 1, "buff_y": .1}],
    "layout_next_to": [{"direction": "up"}, {"direction": "lower_left", "buff": .1}],
    "layout_align_to": [{"direction": "up"}, {"direction": "right"}],
    "layout_to_edge": [{"direction": "left"}, {"direction": "up", "buff": 1}],
    "layout_to_corner": [{"direction": "lower_left"}],
    "layout_flip": [{"axis": "horizontal"}],
    "layout_stretch": [{"axis": "horizontal"}, {"axis": "depth"}],
    "layout_fit_frame": [{"max_width": 1}, {"max_height": .5}],
    "layout_rotate_about_point": [{"angle": -.7, "point": [2, 1]}],
    "arc_between_points": [{"angle": -2}, {"start": [0, -1], "end": [1, 2], "angle": 4}],
    "curved_arrow": [{"angle": -1}],
    "smooth_path": [{"points": [[-3, 0], [0, 1], [1, -2], [2, 0], [3, 3]]}, {"points": [[0, 0], [2, 1]]}],
    "endpoint_brace": [{"direction": "up", "start": [-2, 1], "end": [2, 1]}],
}


def _points(mobject) -> list[tuple[float, float]]:
    return [(float(point[0]), float(point[1])) for part in mobject.family_members_with_points() for curve in range(part.get_num_curves())
            for point in map(part.get_nth_curve_function(curve), [step / 24 for step in range(25)])]


def _far(points, others) -> float:
    """The largest distance from a point to the polyline of the others."""
    return max(min(math.dist(point, other) for other in others) for point in points)


def _dense(paths, closed) -> list[tuple[float, float]]:
    result = []
    for path in paths:
        ring = [*path, path[0]] if closed else path
        for start, end in zip(ring, ring[1:], strict=False):
            steps = max(int(math.dist(start, end) / .02), 1)
            result += [(start[0] + (end[0] - start[0]) * i / steps, start[1] + (end[1] - start[1]) * i / steps) for i in range(steps + 1)]
    return result


CASES = [(kind, parameters) for kind in sorted(DERIVED_SHAPES) for parameters in [{}, *VARIANTS.get(kind, [])]]


@pytest.mark.parametrize(("kind", "parameters"), CASES, ids=[f"{kind}-{index}" for index, (kind, _) in enumerate(CASES)])
def test_the_shape_is_the_one_manim_draws(kind, parameters):
    component = COMPONENT_BY_ID[BY_KIND[kind]]
    nodes = [{"id": "it", "componentId": component["id"], "parameters": parameters}]
    edges = []
    for port in component["inputs"]:
        sources = ["shape", "other"] if port["id"] == "objects" else ["other"] if port["id"] == "target" else ["shape"]
        edges += [{"id": f"{port['id']}-{source}", "source": source, "sourceHandle": "object", "target": "it", "targetHandle": port["id"]} for source in sources]
    if edges:
        nodes += [{"id": "shape", "componentId": "geometry.polygon", "parameters": {"vertices": [[-1, 0], [1.5, .25], [.5, 1.5]]}},
                  {"id": "other", "componentId": "geometry.dot", "parameters": {"x": 3, "y": -1, "radius": .4}}]
    analysis = migrate_editor_scene(NodeGraph.model_validate({"nodes": nodes, "edges": edges}), [], SceneConfig())
    assert analysis.ir is not None, analysis.validation.issues
    space = {**vars(manim), "np": __import__("numpy")}
    for item in lower_scene(analysis.ir).objects:
        exec(f"{_var(item.node_id)} = {_object_expression(item, item.inputs)}", space)  # noqa: S102
    drawn = space[_var("it")]
    evaluated = evaluate_scene(analysis.ir, 0)
    fast = next(item for item in evaluated.objects if item.node_id == "it")
    assert not evaluated.warnings
    real, ours = _points(drawn), _dense(fast.paths, fast.closed)
    for axis in (0, 1):
        for index, pick in ((axis, min), (axis + 2, max)):
            assert fast.bounds[index] == pytest.approx(pick(point[axis] for point in real), abs=.2 if fast.fidelity == "approximate" else .06)
    if fast.fidelity == "exact":
        assert _far(real, ours) < .05
        assert _far(ours[::5], real) < .3
    fill = float(drawn.family_members_with_points()[0].get_fill_opacity())
    if fast.closed and fast.fidelity == "exact":
        assert fast.fill_opacity == pytest.approx(fill, abs=.01)
