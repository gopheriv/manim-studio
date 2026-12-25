from __future__ import annotations

import ast
import math
import unittest
from unittest.mock import patch

import manim
import numpy as np
from catalog_fixture_utils import execute_construct_without_render
from fastapi.testclient import TestClient

from app.compilation import AnimationIR, ObjectIR, SceneIR, _generate_code
from app.compiler import SceneRequirements, compile_graph, compute_scene_requirements
from app.ir import migrate_editor_scene
from app.main import app
from app.scene_evaluator import evaluate_scene
from app.schemas import GraphRequest, SceneConfig, TimelineEvent
from app.temporal import analyze_timeline


def request(nodes, edges, timeline) -> GraphRequest:
    return GraphRequest.model_validate({"graph": {"nodes": nodes, "edges": edges}, "timeline": timeline})


def evaluate(scene: GraphRequest, time: float):
    analysis = migrate_editor_scene(scene.graph, scene.timeline, scene.scene)
    assert analysis.ir is not None, analysis.validation.issues
    return evaluate_scene(analysis.ir, time)


class SceneEvaluatorTests(unittest.TestCase):
    def test_framing_distinguishes_hidden_crossing_outside_and_exact_contact(self) -> None:
        from manim import Camera, tempconfig

        scene = request([
            {"id": "dot", "componentId": "geometry.dot", "parameters": {"y": 2, "radius": .5}},
            {"id": "rise", "componentId": "animation.shift", "parameters": {"x": 0, "y": 4}},
            {"id": "show", "componentId": "animation.fade_in"},
            {"id": "hide", "componentId": "animation.fade_out"},
        ], [{"id": f"wire-{name}", "source": "dot", "target": name} for name in ("rise", "show", "hide")],
            [{"nodeId": "show", "start": .1, "duration": .2}, {"nodeId": "rise", "start": .3, "duration": 1},
             {"nodeId": "hide", "start": 1.3, "duration": .4}])
        scene.scene.frame_width = 8
        scene.scene.frame_height = 8
        scene.scene.pixel_width = 320
        scene.scene.pixel_height = 240
        with tempconfig({"frame_width": 8, "frame_height": 8, "pixel_width": 320, "pixel_height": 240}):
            self.assertEqual(Camera().frame_height, 6)
        with TestClient(app) as client, patch("app.api_support.render_manager.preview_frame") as renderer:
            for time, placement in [
                (.1, "hidden"), (.3, "inside"), (.425, "inside"),
                (.55, "crossing"), (.675, "crossing"), (.7, "outside"), (1.7, "hidden"),
            ]:
                with self.subTest(time=time):
                    response = client.post("/api/graphs/evaluate", json={**scene.model_dump(by_alias=True), "time": time})
                    self.assertEqual(response.status_code, 200, response.text)
                    state = response.json()
                    self.assertTrue(state["supported"])
                    self.assertEqual((state["frameWidth"], state["frameHeight"]), (8, 6))
                    self.assertEqual(state["objects"][0]["framePlacement"], placement)
            renderer.assert_not_called()

    def test_shape_transforms_match_native_manim_at_intermediate_times(self) -> None:
        from manim import Rectangle

        scene = request([
            {"id": "shape", "componentId": "geometry.rectangle", "parameters": {"width": 2, "height": 1}},
            {"id": "turn", "componentId": "animation.rotate", "parameters": {"angle": math.pi/2}},
            {"id": "move", "componentId": "animation.shift", "parameters": {"x": 2, "y": 1}},
            {"id": "resize", "componentId": "animation.scale", "parameters": {"factor": 2}},
        ], [{"id": name, "source": "shape", "target": name} for name in ("turn", "move", "resize")],
            [{"nodeId": "turn", "start": 0, "duration": 2}, {"nodeId": "move", "start": 2, "duration": 1},
             {"nodeId": "resize", "start": 3, "duration": 1}])
        observed = []
        def sample(native):
            shape = next(item for item in native.mobjects if isinstance(item, Rectangle))
            observed.append((shape.get_center()[:2], (shape.get_left()[0], shape.get_bottom()[1],
                                                     shape.get_right()[0], shape.get_top()[1])))

        code = compile_graph(scene.graph, scene.timeline, scene.scene).code
        execute_construct_without_render(code, sample=sample)
        for time, (position, bounds) in zip((.5, 2.25, 3.25), observed, strict=True):
            state = evaluate(scene, time)
            self.assertTrue(state.supported, state.warnings)
            shape, = state.objects
            for approximate, actual in zip(shape.position, position, strict=True):
                self.assertAlmostEqual(approximate, actual, places=5)
            for approximate, actual in zip(shape.bounds, bounds, strict=True):
                self.assertAlmostEqual(approximate, actual, delta=.02)
        resized, = evaluate(scene, 4).objects
        self.assertAlmostEqual(resized.transform[1], -2, places=5)
        self.assertAlmostEqual(resized.transform[2], 2, places=5)
        self.assertAlmostEqual(resized.transform[4], 2, places=5)

    def test_halfway_style_and_reintroduction_preserve_motion_and_opacity(self) -> None:
        scene = request([
            {"id": "dot", "componentId": "geometry.dot", "parameters": {"color": "#0000ff"}},
            {"id": "move", "componentId": "animation.shift", "parameters": {"x": 4}},
            {"id": "style", "componentId": "animation.animate_style", "parameters": {"color": "#ff0000", "fill_opacity": .5}},
            {"id": "remove", "componentId": "animation.fade_out"},
            {"id": "return", "componentId": "animation.fade_in"},
        ], [{"id": name, "source": "dot", "target": name} for name in ("move", "style", "remove", "return")],
            [{"nodeId": "move", "start": 0, "duration": 2}, {"nodeId": "style", "start": 1, "duration": 2},
             {"nodeId": "remove", "start": 3, "duration": 1}, {"nodeId": "return", "start": 4, "duration": 1}])
        halfway, = evaluate(scene, 2).objects
        self.assertAlmostEqual(halfway.position[0], 4)
        self.assertEqual(halfway.color, "#800080")
        self.assertAlmostEqual(halfway.fill_opacity, .75)
        removed, = evaluate(scene, 4).objects
        self.assertAlmostEqual(removed.fill_opacity, 0)
        returned, = evaluate(scene, 5).objects
        self.assertTrue(returned.visible)
        self.assertAlmostEqual(returned.fill_opacity, .5)

    def test_axes_carry_the_ticks_and_arrowheads_that_manim_draws(self) -> None:
        from manim import Axes

        for low, high in [(-3, 3), (0, 5), (-2.6, 2.6), (-0.5, 2.25), (-4, 0)]:
            with self.subTest(low=low, high=high):
                scene = request([
                    {"id": "axes", "componentId": "geometry.axes", "parameters": {
                        "x_min": low, "x_max": high, "y_min": -1, "y_max": 1, "x_length": 6, "y_length": 4}},
                    {"id": "show", "componentId": "animation.fade_in"},
                ], [{"id": "wire", "source": "axes", "target": "show"}], [{"nodeId": "show", "start": 0, "duration": 1}])
                drawn, = evaluate(scene, 1).objects
                axis = Axes(x_range=[low, high, 1], y_range=[-1, 1, 1], x_length=6, y_length=4).x_axis
                expected = sorted(float(axis.number_to_point(value)[0]) for value in axis.get_tick_range())
                ticks = sorted(
                    path[0][0] for path in drawn.paths
                    if len(path) == 2 and math.isclose(path[0][0], path[1][0], abs_tol=1e-9)
                    and math.isclose(abs(path[0][1] - path[1][1]), .2, abs_tol=1e-9)
                )
                self.assertEqual(len(ticks), len(expected))
                for tick, wanted in zip(ticks, expected, strict=True):
                    self.assertAlmostEqual(tick, wanted, places=5)
                heads = [path for path in drawn.paths if len(path) == 4]
                self.assertEqual(len(heads), 2)
                self.assertAlmostEqual(heads[0][0][0], float(axis.tip.tip_point[0]), places=5)

    def test_tracker_point_uses_axes_scaling_and_requested_time(self) -> None:
        scene = request([
            {"id": "axes", "componentId": "geometry.axes", "parameters": {"x_min": -2, "x_max": 2, "y_min": -2, "y_max": 2, "x_length": 8, "y_length": 4}},
            {"id": "tracker", "componentId": "reactive.scalar_tracker", "parameters": {"value": -1}},
            {"id": "point", "componentId": "reactive.point_on_graph", "parameters": {"expression": "x**2"}},
            {"id": "show", "componentId": "animation.fade_in"},
            {"id": "sweep", "componentId": "animation.animate_tracker", "parameters": {"target_value": 1}},
        ], [
            {"id": "axes-point", "source": "axes", "target": "point", "targetHandle": "axes"},
            {"id": "tracker-point", "source": "tracker", "sourceHandle": "tracker", "target": "point", "targetHandle": "tracker"},
            {"id": "show-point", "source": "point", "target": "show"},
            {"id": "tracker-sweep", "source": "tracker", "sourceHandle": "tracker", "target": "sweep", "targetHandle": "tracker"},
        ], [{"nodeId": "show", "start": 0, "duration": .5}, {"nodeId": "sweep", "start": .5, "duration": 2}])
        state = evaluate(scene, 1)
        point = next(item for item in state.objects if item.node_id == "point")
        self.assertEqual(point.position, (-1, .25))
        scene.timeline[1].start = .25
        concurrent = evaluate(scene, 1)
        self.assertFalse(concurrent.supported)
        self.assertEqual(concurrent.warnings[0].category, "stateful")

    def test_native_effects_return_fallback_and_evaluation_never_launches_renderer(self) -> None:
        nothing_known = request([
            {"id": "line", "componentId": "plot.number_line"},
            {"id": "shake", "componentId": "animation.wiggle"},
        ], [{"id": "w", "source": "line", "target": "shake"}], [{"nodeId": "shake", "start": 0, "duration": 1}])
        partial_mixed = request([
            {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1.2}},
            {"id": "draw", "componentId": "animation.create"},
            {"id": "dot", "componentId": "geometry.dot", "parameters": {"x": 2, "y": 0}},
            {"id": "shake", "componentId": "animation.wiggle"},
        ], [
            {"id": "w1", "source": "circle", "target": "draw"},
            {"id": "w2", "source": "dot", "target": "shake"},
        ], [
            {"nodeId": "draw", "start": 0, "duration": 1},
            {"nodeId": "shake", "start": 0, "duration": 1},
        ])
        with TestClient(app) as client, patch("app.api_support.render_manager.preview_frame") as renderer:
            response_unknown = client.post("/api/graphs/evaluate", json={**nothing_known.model_dump(by_alias=True), "time": .5})
            response_partial = client.post("/api/graphs/evaluate", json={**partial_mixed.model_dump(by_alias=True), "time": .5})
        self.assertEqual(response_unknown.status_code, 200)
        body_unknown = response_unknown.json()
        self.assertFalse(body_unknown["supported"])
        self.assertFalse(body_unknown["partial"])
        self.assertEqual(body_unknown["objects"], [])
        self.assertEqual({w["nodeId"] for w in body_unknown["warnings"]}, {"line", "shake"})

        self.assertEqual(response_partial.status_code, 200)
        body_partial = response_partial.json()
        self.assertFalse(body_partial["supported"])
        self.assertTrue(body_partial["partial"])
        by_id = {obj["nodeId"]: obj for obj in body_partial["objects"]}
        self.assertEqual(set(by_id), {"circle", "dot"})
        self.assertEqual(by_id["circle"]["fidelity"], "exact")
        self.assertTrue(by_id["circle"]["visible"])
        self.assertEqual(by_id["dot"]["fidelity"], "frozen")
        self.assertEqual(body_partial["warnings"][0]["nodeId"], "shake")
        renderer.assert_not_called()

    def test_analytic_motion_uses_physical_time_and_connected_si_values(self) -> None:
        from manim import Dot

        scene = request([
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "velocity", "componentId": "physics.velocity", "parameters": {"x": 3, "y": 4}},
            {"id": "path", "componentId": "physics.kinematic_path", "parameters": {"duration": 2, "ay": -2}},
            {"id": "move", "componentId": "animation.move_along_path"},
        ], [
            {"id": "velocity-path", "source": "velocity", "sourceHandle": "velocity", "target": "path", "targetHandle": "velocity"},
            {"id": "dot-move", "source": "dot", "target": "move"},
            {"id": "path-move", "source": "path", "target": "move", "targetHandle": "path"},
        ], [{"nodeId": "move", "start": 0, "duration": 4}])
        state = evaluate(scene, 2)
        self.assertTrue(state.supported, state.warnings)
        dot = next(item for item in state.objects if item.node_id == "dot")
        self.assertEqual(dot.position, (3, 3))
        self.assertFalse(next(item for item in state.objects if item.node_id == "path").visible)
        observed = []
        def sample(native):
            observed.append(next(item.get_center() for item in native.mobjects if isinstance(item, Dot)))
        native = execute_construct_without_render(compile_graph(scene.graph, scene.timeline, scene.scene).code, sample=sample)
        for time, expected in ((1, observed[0]), (4, next(item.get_center() for item in native.mobjects if isinstance(item, Dot)))):
            dot = next(item for item in evaluate(scene, time).objects if item.node_id == "dot")
            self.assertAlmostEqual(dot.position[0], expected[0], places=5)
            self.assertAlmostEqual(dot.position[1], expected[1], places=5)

        for component, values, expected in [
            ("physics.projectile_path", {"speed": 10, "angle_degrees": 30, "gravity": 10}, (2.5*math.cos(math.pi/6), .9375)),
            ("physics.oscillation_path", {"center_x": 2, "center_y": 1, "amplitude": 3, "frequency": .5, "duration": 2}, (2, 1)),
            ("physics.spring_path", {"center_x": 2, "center_y": 1, "spring_constant": 8, "displacement": 1, "duration": math.pi}, (2, 1)),
        ]:
            with self.subTest(model=component):
                extra_nodes, extra_edges = [], []
                if component == "physics.spring_path":
                    extra_nodes = [{"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}}]
                    extra_edges = [{"id": "mass-path", "source": "mass", "sourceHandle": "mass", "target": "path", "targetHandle": "mass"}]
                model = request([
                    {"id": "dot", "componentId": "geometry.dot"},
                    {"id": "path", "componentId": component, "parameters": values},
                    {"id": "move", "componentId": "animation.move_along_path"},
                    *extra_nodes,
                ], [
                    {"id": "dot-move", "source": "dot", "target": "move"},
                    {"id": "path-move", "source": "path", "target": "move", "targetHandle": "path"},
                    *extra_edges,
                ], [{"nodeId": "move", "start": 0, "duration": 4}])
                dot = next(item for item in evaluate(model, 1).objects if item.node_id == "dot")
                for actual, coordinate in zip(dot.position, expected, strict=True):
                    self.assertAlmostEqual(actual, coordinate, places=5)

    def test_create_uncreate_grow_and_compound_animations_evaluate_cleanly(self) -> None:
        scene = request([
            {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1.0}},
            {"id": "arrow", "componentId": "geometry.arrow", "parameters": {"start": [-2, 0], "end": [2, 0]}},
            {"id": "tri", "componentId": "geometry.triangle", "parameters": {"size": 2.0}},
            {"id": "draw", "componentId": "animation.create"},
            {"id": "erase", "componentId": "animation.uncreate"},
            {"id": "grow_arr", "componentId": "animation.grow_arrow"},
            {"id": "grow_tri", "componentId": "animation.grow"},
            {"id": "stagger", "componentId": "animation.lagged_start", "parameters": {"lag_ratio": 0.5}},
        ], [
            {"id": "e1", "source": "circle", "target": "draw"},
            {"id": "e2", "source": "circle", "target": "erase"},
            {"id": "e3", "source": "arrow", "target": "grow_arr"},
            {"id": "e4", "source": "tri", "target": "grow_tri"},
            {"id": "e5", "source": "grow_arr", "sourceHandle": "animation", "target": "stagger", "targetHandle": "steps"},
            {"id": "e6", "source": "grow_tri", "sourceHandle": "animation", "target": "stagger", "targetHandle": "steps"},
        ], [
            {"nodeId": "draw", "start": 0, "duration": 1},
            {"nodeId": "stagger", "start": 1, "duration": 1.5},
            {"nodeId": "erase", "start": 2.5, "duration": 1},
        ])
        start_state = evaluate(scene, 0.0)
        self.assertTrue(start_state.supported, start_state.warnings)
        self.assertFalse(start_state.partial)
        by_id_0 = {o.node_id: o for o in start_state.objects}
        self.assertFalse(by_id_0["circle"].visible)

        mid_create = {o.node_id: o for o in evaluate(scene, 0.5).objects}
        self.assertTrue(mid_create["circle"].visible)
        self.assertFalse(mid_create["circle"].closed)

        # During lagged start (total=1.5, lag=0.5): arrow runs [1.0, 2.0], tri runs [1.5, 2.5].
        early_stagger = {o.node_id: o for o in evaluate(scene, 1.25).objects}
        self.assertTrue(early_stagger["arrow"].visible)
        self.assertFalse(early_stagger["tri"].visible)
        # Arrow grows from start point x=-2 so left bound stays near -2 while right bound is < 2.
        self.assertAlmostEqual(early_stagger["arrow"].bounds[0], -2.0, places=3)
        self.assertLess(early_stagger["arrow"].bounds[2], 1.0)

        end_state = {o.node_id: o for o in evaluate(scene, 3.5).objects}
        self.assertFalse(end_state["circle"].visible)
        self.assertTrue(end_state["arrow"].visible)
        self.assertTrue(end_state["tri"].visible)

    def test_transforms_emphasis_pointwise_and_complex_functions_evaluate(self) -> None:
        scene = request([
            {"id": "sq", "componentId": "geometry.square", "parameters": {"side": 2.0, "color": "#58a6ff"}},
            {"id": "hex", "componentId": "geometry.regular_polygon", "parameters": {"sides": 6, "radius": 1.2, "color": "#91d4bd"}},
            {"id": "dot", "componentId": "geometry.dot", "parameters": {"x": 1.0, "y": 1.0}},
            {"id": "line", "componentId": "geometry.line", "parameters": {"start": [-1, 1], "end": [1, 1]}},
            {"id": "morph", "componentId": "animation.replacement_transform"},
            {"id": "pulse", "componentId": "animation.indicate"},
            {"id": "warp", "componentId": "animation.apply_pointwise_function", "parameters": {"x_expression": "x + 0.5*y", "y_expression": "y"}},
            {"id": "cplx", "componentId": "animation.apply_complex_function", "parameters": {"expression": "z**2"}},
        ], [
            {"id": "m1", "source": "sq", "target": "morph", "targetHandle": "object"},
            {"id": "m2", "source": "hex", "target": "morph", "targetHandle": "target"},
            {"id": "p1", "source": "hex", "target": "pulse"},
            {"id": "w1", "source": "dot", "target": "warp"},
            {"id": "c1", "source": "line", "target": "cplx"},
        ], [
            {"nodeId": "morph", "start": 0, "duration": 1},
            {"nodeId": "pulse", "start": 1, "duration": 1},
            {"nodeId": "warp", "start": 0, "duration": 1},
            {"nodeId": "cplx", "start": 0, "duration": 1},
        ])
        mid = evaluate(scene, 0.5)
        self.assertTrue(mid.supported, mid.warnings)
        mid_by_id = {o.node_id: o for o in mid.objects}
        self.assertTrue(mid_by_id["sq"].visible)
        self.assertFalse(mid_by_id["hex"].visible)

        at_peak = {o.node_id: o for o in evaluate(scene, 1.5).objects}
        self.assertFalse(at_peak["sq"].visible)
        self.assertTrue(at_peak["hex"].visible)
        # Indicate scales hex up by 1.2x at midpoint of [1, 2].
        self.assertGreater(at_peak["hex"].bounds[2] - at_peak["hex"].bounds[0], 2.5)
        # Pointwise x + 0.5*y moved dot at (1, 1) to (1.5, 1.0).
        self.assertAlmostEqual(at_peak["dot"].position[0], 1.5, places=3)
        # Complex z**2 maps (0, 1) -> (-1, 0) and (1, 1) -> (0, 2).
        line_pts = [pt for path in at_peak["line"].paths for pt in path]
        self.assertTrue(any(abs(x - (-1.0)) < 0.1 and abs(y - 0.0) < 0.1 for x, y in line_pts))

    def test_indicate_returns_to_normal_and_renders_the_size_the_preview_shows(self) -> None:
        for easing in ("linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"):
            with self.subTest(easing=easing):
                scene = request([
                    {"id": "ring", "componentId": "geometry.circle", "parameters": {"radius": 2.0}},
                    {"id": "pulse", "componentId": "animation.indicate"},
                ], [{"id": "e", "source": "ring", "target": "pulse"}],
                    [{"nodeId": "pulse", "start": 0, "duration": 1, "easing": easing}])
                code = compile_graph(scene.graph, scene.timeline, scene.scene).code
                calls = [node for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Call)
                         and isinstance(node.func, ast.Name) and node.func.id == "Indicate"]
                self.assertEqual(len(calls), 1)
                ring = manim.Circle(radius=2.0)
                animation = eval(ast.unparse(calls[0]), {**vars(manim), "np": np, "obj_ring": ring})  # noqa: S307
                animation.begin()
                for time in (0.0, 0.3, 0.5, 0.8, 1.0):
                    animation.interpolate(time)
                    bounds = next(item for item in evaluate(scene, time).objects if item.node_id == "ring").bounds
                    self.assertAlmostEqual(ring.width, bounds[2] - bounds[0], places=2)
                animation.finish()
                self.assertAlmostEqual(ring.width, 4.0, places=6)
                self.assertEqual(ring.get_color(), manim.Circle(radius=2.0).get_color())

    def test_new_shapes_overlays_and_deterministic_traced_path_seek_independence(self) -> None:
        scene = request([
            {"id": "plane", "componentId": "geometry.number_plane"},
            {"id": "ann", "componentId": "geometry.annulus", "parameters": {"inner_radius": 0.5, "outer_radius": 1.2}},
            {"id": "sec", "componentId": "geometry.sector", "parameters": {"radius": 1.0, "start_angle": 0, "angle": 1.57}},
            {"id": "dash", "componentId": "geometry.dashed_line", "parameters": {"start": [-2, -1], "end": [2, -1]}},
            {"id": "darr", "componentId": "geometry.double_arrow", "parameters": {"start": [-1, 2], "end": [1, 2]}},
            {"id": "brace", "componentId": "geometry.brace", "parameters": {"direction": "down"}},
            {"id": "lbl", "componentId": "typography.text", "parameters": {"text": "Orbit", "x": -4, "y": 2}},
            {"id": "grp", "componentId": "geometry.group"},
            {"id": "t", "componentId": "reactive.scalar_tracker", "parameters": {"value": 0}},
            {"id": "pt", "componentId": "reactive.parametric_point", "parameters": {"x_expression": "cos(t)", "y_expression": "sin(t)"}},
            {"id": "trail", "componentId": "reactive.trace_path", "parameters": {"trail_seconds": 0.6}},
            {"id": "show_grp", "componentId": "animation.fade_in"},
            {"id": "show_brace", "componentId": "animation.create"},
            {"id": "show_lbl", "componentId": "animation.write"},
            {"id": "show_pt", "componentId": "animation.fade_in"},
            {"id": "show_trail", "componentId": "animation.fade_in"},
            {"id": "sweep", "componentId": "animation.animate_tracker", "parameters": {"target_value": 3.14159}},
        ], [
            {"id": "g1", "source": "plane", "target": "grp", "targetHandle": "objects"},
            {"id": "g2", "source": "ann", "target": "grp", "targetHandle": "objects"},
            {"id": "g3", "source": "sec", "target": "grp", "targetHandle": "objects"},
            {"id": "g4", "source": "dash", "target": "grp", "targetHandle": "objects"},
            {"id": "g5", "source": "darr", "target": "grp", "targetHandle": "objects"},
            {"id": "b1", "source": "darr", "target": "brace"},
            {"id": "p1", "source": "t", "sourceHandle": "tracker", "target": "pt", "targetHandle": "tracker"},
            {"id": "tr1", "source": "pt", "target": "trail"},
            {"id": "a1", "source": "grp", "target": "show_grp"},
            {"id": "a2", "source": "brace", "target": "show_brace"},
            {"id": "a3", "source": "lbl", "target": "show_lbl"},
            {"id": "a4", "source": "pt", "target": "show_pt"},
            {"id": "a5", "source": "trail", "target": "show_trail"},
            {"id": "a6", "source": "t", "sourceHandle": "tracker", "target": "sweep", "targetHandle": "tracker"},
        ], [
            {"nodeId": "show_grp", "start": 0, "duration": 0.4},
            {"nodeId": "show_brace", "start": 0, "duration": 0.4},
            {"nodeId": "show_lbl", "start": 0, "duration": 0.4},
            {"nodeId": "show_pt", "start": 0, "duration": 0.2},
            {"nodeId": "show_trail", "start": 0, "duration": 0.2},
            {"nodeId": "sweep", "start": 0.2, "duration": 2.0},
        ])
        analysis = migrate_editor_scene(scene.graph, scene.timeline, scene.scene)
        assert analysis.ir is not None
        cold_mid = evaluate_scene(analysis.ir, 1.2)
        self.assertTrue(cold_mid.supported, cold_mid.warnings)
        _ = evaluate_scene(analysis.ir, 2.2)
        _ = evaluate_scene(analysis.ir, 0.1)
        rewound_mid = evaluate_scene(analysis.ir, 1.2)

        cold_trail = next(o for o in cold_mid.objects if o.node_id == "trail")
        rewound_trail = next(o for o in rewound_mid.objects if o.node_id == "trail")
        self.assertEqual(cold_trail.paths, rewound_trail.paths)
        self.assertGreater(len(cold_trail.paths[0]), 20)
        lbl = next(o for o in cold_mid.objects if o.node_id == "lbl")
        self.assertEqual(lbl.fidelity, "approximate")

    def test_scene_requirements_and_2d_moving_camera_overlap_capability(self) -> None:
        # 1. SceneRequirements separates 3D, 2D moving camera, TeX, and fixed overlay cleanly.
        req_2d = compute_scene_requirements([{"kind": "circle"}, {"kind": "shift"}])
        self.assertEqual(req_2d, SceneRequirements(False, False, False, False))
        self.assertEqual(req_2d.scene_class, "Scene")

        req_moving = compute_scene_requirements([
            {"kind": "formula", "manimSymbols": ["MathTex"]},
            {"kind": "camera_2d_move"},
        ])
        self.assertEqual(req_moving, SceneRequirements(False, True, True, False))
        self.assertEqual(req_moving.scene_class, "MovingCameraScene")

        req_3d = compute_scene_requirements([
            {"kind": "three_d_axes"},
            {"kind": "camera_fixed_in_frame"},
        ])
        self.assertEqual(req_3d, SceneRequirements(True, False, False, True))
        self.assertEqual(req_3d.scene_class, "ThreeDScene")

        # 2. Temporal analysis allows 2D moving camera to overlap staggered & composed object animations,
        # while conflicting on overlapping 2D camera moves and keeping 3D camera restrictions intact.
        defs_2d = {
            "dot": {"kind": "dot"},
            "shift": {"kind": "shift"},
            "style": {"kind": "motion_animate_style"},
            "cam": {"kind": "camera_2d_move"},
        }
        incoming_2d = {("shift", "object"): ["dot"], ("style", "object"): ["dot"]}
        tl_2d = [
            TimelineEvent(id="e1", nodeId="shift", start=0.0, duration=2.0),
            TimelineEvent(id="e2", nodeId="style", start=0.5, duration=1.5),
            TimelineEvent(id="e3", nodeId="cam", start=0.25, duration=1.5),
        ]
        temporal_2d = analyze_timeline(defs_2d, incoming_2d, tl_2d)
        self.assertEqual(temporal_2d.issues, [])
        self.assertIn("shift", temporal_2d.composed)
        self.assertIn("style", temporal_2d.composed)
        self.assertEqual({r.node_id for r in temporal_2d.access["cam"].writes}, {"@camera_2d"})

        # Two overlapping 2D camera actions conflict on @camera_2d.
        defs_2d_conflict = {**defs_2d, "zoom": {"kind": "camera_2d_zoom"}}
        tl_conflict = [*tl_2d, TimelineEvent(id="e4", nodeId="zoom", start=1.0, duration=1.0)]
        temporal_conflict = analyze_timeline(defs_2d_conflict, incoming_2d, tl_conflict)
        self.assertEqual([i.code for i in temporal_conflict.issues], ["timeline.resource_conflict"])
        self.assertEqual(temporal_conflict.issues[0].target_id, "@camera_2d")

        # Existing 3D camera restrictions remain enforced.
        defs_3d = {**defs_2d, "cam": {"kind": "camera_move"}}
        temporal_3d = analyze_timeline(defs_3d, incoming_2d, tl_2d)
        codes_3d = {i.code for i in temporal_3d.issues}
        self.assertIn("timeline.camera_overlap", codes_3d)
        self.assertIn("timeline.camera_composition", codes_3d)

        # 3. Compiler emits MovingCameraScene without set_camera_orientation and executes in ManimCE.
        lowered = SceneIR(
            config=SceneConfig(),
            objects=(ObjectIR(node_id="dot", component_id="geometry.dot", kind="dot",
                              parameters={"x": 0.0, "y": 0.0, "radius": 0.2, "color": "#58a6ff"}, inputs={}),),
            animations=(
                AnimationIR(node_id="move_dot", kind="shift", parameters={"x": 2.0, "y": 0.0},
                            inputs={"object": "dot"}, start=0.0, duration=2.0, easing="linear"),
                AnimationIR(node_id="pan_cam", kind="camera_2d_move", parameters={"x": 1.0, "y": 0.5, "zoom": 2.0},
                            inputs={}, start=0.5, duration=1.5, easing="smooth"),
            ),
            scene_class="MovingCameraScene",
        )
        code, _ = _generate_code(lowered)
        self.assertIn("class GeneratedScene(MovingCameraScene):", code)
        self.assertNotIn("set_camera_orientation", code)
        self.assertIn("self.camera.frame.animate", code)
        native = execute_construct_without_render(code)
        self.assertAlmostEqual(float(native.camera.frame.get_center()[0]), 1.0, places=3)
        self.assertAlmostEqual(float(native.camera.frame.get_center()[1]), 0.5, places=3)
        self.assertAlmostEqual(float(native.camera.frame.width), lowered.config.frame_width / 2.0, places=3)
