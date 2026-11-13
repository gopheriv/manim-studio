from __future__ import annotations

import math
import unittest
from unittest.mock import patch

from catalog_fixture_utils import execute_construct_without_render
from fastapi.testclient import TestClient

from app.compiler import compile_graph
from app.ir import migrate_editor_scene
from app.main import app
from app.scene_evaluator import evaluate_scene
from app.schemas import GraphRequest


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
        scene = request([{"id": "shape", "componentId": "geometry.circle"},
                         {"id": "draw", "componentId": "animation.create"}],
                        [{"id": "show", "source": "shape", "target": "draw"}],
                        [{"nodeId": "draw", "start": 0, "duration": 1}])
        with TestClient(app) as client, patch("app.api_support.render_manager.preview_frame") as renderer:
            response = client.post("/api/graphs/evaluate", json={**scene.model_dump(by_alias=True), "time": .5})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["supported"])
        self.assertEqual(response.json()["objects"], [])
        self.assertEqual(response.json()["warnings"][0]["nodeId"], "draw")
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
