from __future__ import annotations

import numpy as np
from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_analysis
from app.ir import migrate_editor_scene
from app.schemas import GraphRequest

AXES = {"x_min": -1.5, "x_max": 2, "y_min": -1.5, "y_max": 4.5, "x_length": 3.5, "y_length": 6}


def build(nodes, edges, events) -> str:
    request = GraphRequest.model_validate({
        "graph": {"nodes": nodes, "edges": edges},
        "timeline": [{"nodeId": node_id, "start": start, "duration": 0.5} for node_id, start in events],
    })
    result = compile_analysis(migrate_editor_scene(request.graph, request.timeline, request.scene))
    assert result.valid, result.issues
    return result.code


def family(code: str):
    rendered = execute_construct_without_render(code)
    return [member for mobject in rendered.mobjects for member in mobject.get_family()]


def shift(node_id, target, x, y):
    return ({"id": node_id, "componentId": "animation.shift", "parameters": {"x": x, "y": y}},
            {"id": f"e_{node_id}", "source": target, "target": node_id})


def show(node_id, target, kind="animation.create"):
    return {"id": node_id, "componentId": kind}, {"id": f"e_{node_id}", "source": target, "target": node_id}


def test_coordinate_label_shown_after_the_axes_moved_marks_the_moved_point():
    # The live run moved the axes left, then labelled (1, 1).
    nodes = [{"id": "axes", "componentId": "geometry.axes", "parameters": AXES},
             {"id": "mark", "componentId": "typography.coordinate_label",
              "parameters": {"x": 1, "y": 1, "label": "(1, 1)", "direction": "right"}}]
    edges = [{"id": "a", "source": "axes", "target": "mark", "targetHandle": "axes"}]
    for node, edge in (show("draw_axes", "axes"), shift("move_axes", "axes", -3.5, 0.2), show("write_mark", "mark", "animation.write")):
        nodes.append(node)
        edges.append(edge)
    members = family(build(nodes, edges, [("draw_axes", 0), ("move_axes", 1), ("write_mark", 2)]))
    axes = next(member for member in members if type(member).__name__ == "Axes")
    dot = next(member for member in members if type(member).__name__ == "Dot")
    assert np.allclose(dot.get_center(), axes.c2p(1, 1), atol=1e-6)


def test_point_label_shown_after_its_point_moved_sits_beside_it():
    nodes = [{"id": "point", "componentId": "geometry.dot", "parameters": {"x": 0, "y": 0}},
             {"id": "label", "componentId": "typography.point_label", "parameters": {"label": "P", "direction": "right"}}]
    edges = [{"id": "a", "source": "point", "target": "label", "targetHandle": "point"}]
    for node, edge in (show("draw_point", "point"), shift("move_point", "point", -3, 2), show("write_label", "label", "animation.write")):
        nodes.append(node)
        edges.append(edge)
    members = family(build(nodes, edges, [("draw_point", 0), ("move_point", 1), ("write_label", 2)]))
    dot = next(member for member in members if type(member).__name__ == "Dot")
    label = next(member for member in members if type(member).__name__ == "Text")
    assert np.allclose(dot.get_center(), [-3, 2, 0])
    assert abs(label.get_center()[1] - 2) < 0.1 and 0 < label.get_left()[0] - dot.get_right()[0] < 0.5


def test_label_moved_together_with_its_point_after_being_shown_is_not_moved_twice():
    nodes = [{"id": "point", "componentId": "geometry.dot", "parameters": {"x": 0, "y": 0}},
             {"id": "label", "componentId": "typography.point_label", "parameters": {"label": "P", "direction": "right"}}]
    edges = [{"id": "a", "source": "point", "target": "label", "targetHandle": "point"}]
    for node, edge in (show("draw_point", "point"), show("write_label", "label", "animation.write"),
                       shift("move_point", "point", 0, -2), shift("move_label", "label", 0, -2)):
        nodes.append(node)
        edges.append(edge)
    members = family(build(nodes, edges, [("draw_point", 0), ("write_label", 1), ("move_point", 2), ("move_label", 2)]))
    label = next(member for member in members if type(member).__name__ == "Text")
    assert abs(label.get_center()[1] + 2) < 0.1
