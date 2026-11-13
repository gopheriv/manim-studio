from __future__ import annotations

import numpy as np
import pytest
from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_analysis
from app.ir import migrate_editor_scene
from app.schemas import GraphRequest

AXES = {"x_min": -2, "x_max": 3, "y_min": -1, "y_max": 6, "x_length": 7, "y_length": 5}


def scene(*, expression="x**2", tangent_x=1.0, claim_x=1.0, other_graph=False) -> GraphRequest:
    nodes = [
        {"id": "axes", "componentId": "geometry.axes", "parameters": AXES},
        {"id": "curve", "componentId": "geometry.function_graph", "parameters": {"expression": expression, "x_min": -1.5, "x_max": 2.4}},
        {"id": "tangent", "componentId": "plot.tangent_at_x", "parameters": {"at_x": tangent_x, "half_width": 1}},
        {"id": "check", "componentId": "control.verify_tangent", "parameters": {"at_x": claim_x}},
        {"id": "show_axes", "componentId": "animation.create"},
        {"id": "show_curve", "componentId": "animation.create"},
        {"id": "show_tangent", "componentId": "animation.create"},
    ]
    edges = [
        {"id": "a", "source": "axes", "target": "curve", "targetHandle": "axes"},
        {"id": "b", "source": "other" if other_graph else "curve", "target": "tangent", "targetHandle": "graph"},
        {"id": "c", "source": "axes", "target": "tangent", "targetHandle": "axes"},
        {"id": "d", "source": "curve", "sourceHandle": "expression", "target": "check", "targetHandle": "function"},
        {"id": "e", "source": "tangent", "sourceHandle": "line", "target": "check", "targetHandle": "line"},
        {"id": "f", "source": "axes", "target": "show_axes"},
        {"id": "g", "source": "curve", "target": "show_curve"},
        {"id": "h", "source": "tangent", "target": "show_tangent"},
    ]
    if other_graph:
        nodes.append({"id": "other", "componentId": "geometry.function_graph", "parameters": {"expression": "x**3"}})
        edges.append({"id": "i", "source": "axes", "target": "other", "targetHandle": "axes"})
    timeline = [{"nodeId": node, "start": index, "duration": 1} for index, node in enumerate(("show_axes", "show_curve", "show_tangent"))]
    return GraphRequest.model_validate({"graph": {"nodes": nodes, "edges": edges}, "timeline": timeline})


def compiled(request: GraphRequest):
    return compile_analysis(migrate_editor_scene(request.graph, request.timeline, request.scene))


def tangent_finding(result):
    return next(finding for finding in result.math_findings if finding.property == "tangent_alignment")


def test_exact_tangent_is_proved_and_drawn_through_the_plotted_point():
    result = compiled(scene())
    assert result.valid, result.issues
    finding = tangent_finding(result)
    assert finding.status == "verified" and "slope 2" in finding.message

    namespace_scene = execute_construct_without_render(result.code)
    tangent = next(mobject for mobject in namespace_scene.mobjects if type(mobject).__name__ == "Line")
    axes = next(mobject for mobject in namespace_scene.mobjects if type(mobject).__name__ == "Axes")
    start, end = tangent.get_start(), tangent.get_end()
    contact = axes.c2p(1, 1)
    # The contact point lies on the segment and the slope matches f'(1) = 2 in axes units.
    assert np.allclose(np.cross(end - start, contact - start)[2], 0, atol=1e-6)
    (x1, y1), (x2, y2) = axes.p2c(start)[:2], axes.p2c(end)[:2]
    assert (y2 - y1) / (x2 - x1) == pytest.approx(2, rel=1e-5)
    assert (x1, x2) == pytest.approx((0, 2))


def shifted(request: GraphRequest, moves: list[tuple[float, tuple[str, ...], float, float]]) -> GraphRequest:
    """Add shift animations: (start time, targets, x, y)."""
    data = request.model_dump(by_alias=True, mode="json")
    for index, (start, targets, x, y) in enumerate(moves):
        for target in targets:
            node_id = f"move_{index}_{target}"
            data["graph"]["nodes"].append({"id": node_id, "componentId": "animation.shift", "parameters": {"x": x, "y": y}})
            data["graph"]["edges"].append({"id": f"edge_{node_id}", "source": target, "target": node_id})
            data["timeline"].append({"nodeId": node_id, "start": start, "duration": 0.5})
    return GraphRequest.model_validate(data)


def touches_curve_at_one(code: str) -> bool:
    rendered = execute_construct_without_render(code)
    family = [member for mobject in rendered.mobjects for member in mobject.get_family()]
    axes = next(member for member in family if type(member).__name__ == "Axes")
    axes_parts = {id(member) for member in axes.get_family()}
    tangent = next(member for member in family if type(member).__name__ == "Line" and id(member) not in axes_parts)
    start, end, contact = tangent.get_start(), tangent.get_end(), axes.c2p(1, 1)
    return bool(np.allclose(np.cross(end - start, contact - start)[2], 0, atol=1e-6))


def test_tangent_introduced_after_the_graph_moved_is_drawn_on_the_moved_graph():
    # The live run moved the axes and parabola left, then introduced the tangent.
    request = scene()
    request.timeline[2] = request.timeline[2].model_copy(update={"start": 3})
    result = compiled(shifted(request, [(2, ("axes", "curve"), -3.3, 0)]))
    assert result.valid, result.issues
    assert touches_curve_at_one(result.code)


def test_tangent_moved_with_its_graph_after_introduction_is_not_moved_twice():
    result = compiled(shifted(scene(), [(3, ("axes", "curve", "tangent"), 0, -1)]))
    assert result.valid, result.issues
    assert touches_curve_at_one(result.code)


def test_transcendental_tangent_is_proved_exactly():
    result = compiled(scene(expression="sin(x)", tangent_x=0.5, claim_x=0.5))
    assert result.valid, result.issues
    assert tangent_finding(result).status == "verified"


def test_a_tangent_at_another_x_is_disproved():
    result = compiled(scene(tangent_x=1.5, claim_x=1.0))
    assert not result.valid
    finding = tangent_finding(result)
    assert finding.status == "disproved" and "different x" in finding.message


def test_a_tangent_on_another_graph_is_rejected():
    result = compiled(scene(other_graph=True))
    assert not result.valid
    assert "same Function Graph" in tangent_finding(result).message


def test_only_a_function_graph_can_feed_the_tangent():
    request = scene()
    request.graph.nodes.append(request.graph.nodes[0].model_copy(update={"id": "circle", "component_id": "geometry.circle", "parameters": {}}))
    edges = [edge.model_copy(update={"source": "circle"}) if edge.id == "b" else edge for edge in request.graph.edges]
    result = compiled(request.model_copy(update={"graph": request.graph.model_copy(update={"edges": edges})}))
    assert not result.valid
    assert any(issue.edge_id == "b" or issue.node_id == "tangent" for issue in result.issues)
