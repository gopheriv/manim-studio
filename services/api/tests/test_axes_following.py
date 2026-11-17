"""Blocks drawn on axes follow axes that moved before the blocks appear, without moving twice."""
from __future__ import annotations

import numpy as np
from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_analysis, follow_anchors, lower_scene
from app.ir import migrate_editor_scene
from app.pipeline.visual_twin import run_twin
from app.schemas import GraphRequest

AXES = {"x_min": -2, "x_max": 3, "y_min": -1, "y_max": 6, "x_length": 7, "y_length": 5}
CURVE = {"expression": "x**2", "x_min": -1.5, "x_max": 2.4}


def scene(*, moves: list[tuple[str, float, float, float]], slope_start: float = 3) -> GraphRequest:
    """Axes, a parabola and a tangent slope group (which plots its own copy of the curve), each introduced in turn.

    ``moves`` adds shift animations: (target, start time, x, y), each lasting 0.5 s.
    """
    nodes = [
        {"id": "axes", "componentId": "geometry.axes", "parameters": AXES},
        {"id": "parabola", "componentId": "geometry.function_graph", "parameters": CURVE},
        {"id": "slope", "componentId": "plot.tangent_slope_group", "parameters": {**CURVE, "at_x": 1}},
        {"id": "show_axes", "componentId": "animation.create"},
        {"id": "show_parabola", "componentId": "animation.create"},
        {"id": "show_slope", "componentId": "animation.create"},
    ]
    edges = [
        {"id": "a", "source": "axes", "target": "parabola", "targetHandle": "axes"},
        {"id": "b", "source": "axes", "target": "slope", "targetHandle": "axes"},
        {"id": "c", "source": "axes", "target": "show_axes"},
        {"id": "d", "source": "parabola", "target": "show_parabola"},
        {"id": "e", "source": "slope", "target": "show_slope"},
    ]
    timeline = [{"nodeId": "show_axes", "start": 1, "duration": 1}, {"nodeId": "show_parabola", "start": 2, "duration": 1},
                {"nodeId": "show_slope", "start": slope_start, "duration": 1}]
    for index, (target, start, x, y) in enumerate(moves):
        node_id = f"move_{index}_{target}"
        nodes.append({"id": node_id, "componentId": "animation.shift", "parameters": {"x": x, "y": y}})
        edges.append({"id": f"edge_{node_id}", "source": target, "target": node_id})
        timeline.append({"nodeId": node_id, "start": start, "duration": 0.5})
    return GraphRequest.model_validate({"graph": {"nodes": nodes, "edges": edges}, "timeline": timeline})


def analysis(request: GraphRequest):
    return migrate_editor_scene(request.graph, request.timeline, request.scene)


def compiled(request: GraphRequest) -> str:
    result = compile_analysis(analysis(request))
    assert result.valid, result.issues
    return result.code


def curves_on_axes(code: str) -> list[bool]:
    """For every plotted curve outside the axes, whether it starts where the axes put f(-1.5) after the scene ran."""
    rendered = execute_construct_without_render(code)
    family = [member for mobject in rendered.mobjects for member in mobject.get_family()]
    axes = next(member for member in family if type(member).__name__ == "Axes")
    axes_parts = {id(member) for member in axes.get_family()}
    curves = list({id(member): member for member in family
                   if type(member).__name__ == "ParametricFunction" and id(member) not in axes_parts}.values())
    assert len(curves) == 2
    return [bool(np.allclose(curve.points[0], axes.c2p(-1.5, 2.25), atol=1e-6)) for curve in curves]


def test_a_block_introduced_after_its_axes_moved_is_drawn_on_the_moved_axes():
    # The live run: the axes and parabola were moved left before they appeared; the slope group was not moved and was
    # drawn where the axes started, with a second parabola beside the real one.
    code = compiled(scene(moves=[("axes", 0, -3.5, 0), ("parabola", 0, -3.5, 0)]))
    assert "_follow_until_shown(" in code
    assert curves_on_axes(code) == [True, True]


def test_a_block_its_author_moved_with_the_axes_is_not_moved_twice():
    # The parabola was moved by its own animation before it appeared, so it does not also follow the axes.
    request = scene(moves=[("axes", 0, -3.5, 0), ("parabola", 0, -3.5, 0)])
    assert follow_anchors(lower_scene(analysis(request).ir)) == {"slope": ("axes", 3)}


def followers(request: GraphRequest) -> set[str]:
    return set(follow_anchors(lower_scene(analysis(request).ir)))


def test_a_block_follows_a_move_that_ends_before_it_appears_but_not_one_still_running():
    assert followers(scene(moves=[("axes", 0, 0, -1)])) == {"parabola", "slope"}
    # The parabola is already on screen when the axes move at 2.2 s; the slope group appears after the move ends.
    assert followers(scene(moves=[("axes", 2.2, 0, -1)])) == {"slope"}
    # The axes are still moving when the slope group appears at 3 s, so it keeps its place, as before.
    assert followers(scene(moves=[("axes", 2.8, 0, -1)])) == set()


def test_a_scene_whose_axes_never_move_before_its_blocks_appear_compiles_as_before():
    for moves in ([], [("axes", 5, 0, -1), ("parabola", 5, 0, -1), ("slope", 5, 0, -1)]):
        code = compiled(scene(moves=moves))
        assert "_follow_until_shown" not in code
        assert curves_on_axes(code) == [True, True]
    # Blocks already on screen are ordinary objects: moving only the axes leaves them where they are, as before.
    code = compiled(scene(moves=[("axes", 5, 0, -1)]))
    assert "_follow_until_shown" not in code and curves_on_axes(code) == [False, False]


def test_the_visual_twin_places_a_following_block_on_the_moved_axes():
    # Far enough left that the moved axes cross the frame edge: the twin must see the slope group there too.
    report = run_twin(analysis(scene(moves=[("axes", 0, -6, 0), ("parabola", 0, -6, 0)])).ir)
    clipped = {finding.node_id: finding.bounds for finding in report.findings if finding.code == "twin.clipped"}
    assert {"axes", "parabola", "slope"} <= set(clipped)
    assert clipped["slope"][0] < -7
