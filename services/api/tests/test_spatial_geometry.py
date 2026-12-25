"""Fast geometry's 3D wire models have the size and place of the ManimCE objects, seen by the same camera."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.compilation.analysis import _lower_scene
from app.compilation.emitters import _object_expression
from app.compilation.ir_models import _var
from app.ir import migrate_editor_scene, validate_imported_ir
from app.registry import COMPONENT_BY_ID
from app.scene_evaluator import evaluate_scene
from app.schemas import GraphRequest, NodeGraph, SceneConfig, TimelineEvent
from app.spatial_geometry import SPATIAL_SHAPES, Camera, spatial_model

manim = pytest.importorskip("manim")
EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
AXES = {"x_min": -1, "x_max": 4, "y_min": -2, "y_max": 3, "z_min": -1, "z_max": 3, "x_length": 5, "y_length": 4, "z_length": 3}
NEEDS = {"point": "three_d.point", "vector": "three_d.vector", "curve": "three_d.parametric_curve", "surface": "three_d.height_surface"}
IDS = {item["kind"]: item["id"] for item in COMPONENT_BY_ID.values() if item["kind"] in SPATIAL_SHAPES}
VARIANTS = {"three_d_sphere": {"radii": [1, 2, .5], "center": [1, 0, -1], "polar_degrees": 120}, "three_d_cone": {"center": [0, 1, 2], "height": 1},
            "three_d_rectangular_prism": {"center": [1, 1, 1]}, "three_d_coordinate_grid": {"plane": "yz", "level": 1}}


def scene(component: str, parameters: dict, events: list[dict] = (), more: list[dict] = ()):  # type: ignore[assignment]
    nodes, edges = [{"id": "it", "componentId": component, "parameters": parameters}], []

    def feed(node_id: str, component_id: str) -> None:
        for port in COMPONENT_BY_ID[component_id]["inputs"]:
            if port["id"] not in {"axes", *NEEDS}:
                continue
            if all(node["id"] != port["id"] for node in nodes):
                source = NEEDS.get(port["id"], "three_d.axes")
                nodes.append({"id": port["id"], "componentId": source, "parameters": AXES if port["id"] == "axes" else {}})
                feed(port["id"], source)
            edges.append({"id": f"{node_id}-{port['id']}", "source": port["id"], "sourceHandle": "object", "target": node_id, "targetHandle": port["id"]})

    feed("it", component)
    for item in more:
        nodes.append(item)
        if COMPONENT_BY_ID[item["componentId"]]["inputs"]:
            edges.append({"id": f"{item['id']}-in", "source": "it", "sourceHandle": "object", "target": item["id"], "targetHandle": "object"})
    analysis = migrate_editor_scene(NodeGraph.model_validate({"nodes": nodes, "edges": edges}), [TimelineEvent.model_validate(item) for item in events], SceneConfig())
    assert analysis.ir is not None, analysis.validation.issues
    return analysis.ir


def drawn(ir):
    space = {**vars(manim), "np": np}
    for item in _lower_scene(ir, validate_imported_ir(ir).validation.parameters).objects:
        exec(f"{_var(item.node_id)} = {_object_expression(item, item.inputs)}", space)  # noqa: S102
    return space[_var("it")]


def model(ir, node_id="it"):
    nodes = {node.id: node for node in ir.nodes}

    def described(name):
        return {"parameters": nodes[name].parameters,
                "related": {edge.target.handle: described(edge.source.node_id) for edge in ir.connections if edge.target.node_id == name}}

    return spatial_model(COMPONENT_BY_ID[nodes[node_id].component_id]["kind"], described(node_id))


@pytest.mark.parametrize("kind", sorted(SPATIAL_SHAPES))
@pytest.mark.parametrize("changed", [False, True])
def test_the_model_has_the_size_and_place_of_the_manim_object(kind, changed):
    if changed and kind not in VARIANTS:
        return
    ir = scene(IDS[kind], VARIANTS[kind] if changed else AXES if kind == "three_d_axes" else {})
    lines = np.array([point for line in model(ir) for point in line])
    real = np.array([point for part in drawn(ir).family_members_with_points() for curve in range(part.get_num_curves())
                     for point in map(part.get_nth_curve_function(curve), (0, .25, .5, .75, 1))])
    # Labels are measured with the text estimate; the tips of drawn axes and lines have a thickness.
    slack = .35 if kind in {"three_d_curve_label", "three_d_axes"} else .08
    assert lines.min(axis=0) == pytest.approx(real.min(axis=0), abs=slack)
    assert lines.max(axis=0) == pytest.approx(real.max(axis=0), abs=slack)


def test_the_camera_is_manim_s():
    from manim.camera.three_d_camera import ThreeDCamera

    points = np.random.default_rng(3).uniform(-4, 4, (30, 3))
    for phi, theta, gamma, zoom in ((65, -45, 0, 1), (0, -90, 0, 1), (30, 120, 15, .7), (80, 10, -40, 1.6)):
        camera = ThreeDCamera(phi=np.radians(phi), theta=np.radians(theta), gamma=np.radians(gamma), zoom=zoom)
        expected = camera.project_points(points.copy())[:, :2]
        assert np.array(Camera(phi, theta, gamma, zoom).project([points.tolist()])[0]) == pytest.approx(expected, abs=1e-6)


def middle(ir, time):
    return next(item for item in evaluate_scene(ir, time).objects if item.node_id == "it").position


def test_the_view_turns_with_the_camera_blocks_and_a_fixed_text_stays():
    move = {"id": "turn", "componentId": "camera.move", "parameters": {"phi_degrees": 0, "theta_degrees": -90}}
    events = [{"id": "e", "nodeId": "turn", "start": 1, "duration": 2, "easing": "linear"}]
    ir = scene("three_d.sphere", {"center": [2, 0, 1]}, events, [move])
    assert middle(ir, .5) == pytest.approx(Camera().project([[(2, 0, 1)]])[0][0], abs=.12)
    assert middle(ir, 2) == pytest.approx(Camera(32.5, -67.5).project([[(2, 0, 1)]])[0][0], abs=.12)
    assert middle(ir, 3) == pytest.approx((2 * 20 / 19, 0), abs=.12)

    fix = {"id": "fix", "componentId": "camera.fixed_in_frame", "parameters": {}}
    ambient = {"id": "spin", "componentId": "camera.ambient_rotation", "parameters": {"degrees_per_second": 30}}
    text = scene("typography.text", {"text": "Title", "x": 1, "y": 3},
                 [{"id": "a", "nodeId": "fix", "start": 0, "duration": .1}, {"id": "b", "nodeId": "spin", "start": 1, "duration": 2}], [fix, ambient])
    for time in (.5, 2, 3):
        item = next(item for item in evaluate_scene(text, time).objects if item.node_id == "it")
        assert item.visible and item.position == pytest.approx((1, 3), abs=.01)


def test_moving_and_scaling_happen_in_space():
    blocks = [{"id": "move", "componentId": "animation.shift", "parameters": {"x": 1, "y": 2}}, {"id": "grow", "componentId": "animation.scale", "parameters": {"factor": 2}}]
    events = [{"id": "a", "nodeId": "move", "start": 0, "duration": 1}, {"id": "b", "nodeId": "grow", "start": 1, "duration": 1}]
    ir = scene("three_d.rectangular_prism", {"dimensions": [1, 1, 1]}, events, blocks)
    shape = next(item for item in evaluate_scene(ir, 2).objects if item.node_id == "it")
    corners = Camera().project([[(1 + x, 2 + y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]])[0]
    assert shape.bounds == pytest.approx((min(p[0] for p in corners), min(p[1] for p in corners), max(p[0] for p in corners), max(p[1] for p in corners)), abs=1e-6)


@pytest.mark.parametrize("path", [path for path in sorted(EXAMPLES.glob("*.json")) if "three_d." in path.read_text(encoding="utf-8")], ids=lambda path: path.stem)
def test_bundled_3d_examples_are_shown_whole(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    request = GraphRequest.model_validate({key: raw[key] for key in ("graph", "timeline", "scene")})
    ir = migrate_editor_scene(request.graph, request.timeline, request.scene).ir
    result = evaluate_scene(ir, evaluate_scene(ir, 0).duration)
    assert not result.warnings and result.supported and any(item.visible for item in result.objects)
