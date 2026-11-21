from __future__ import annotations

import ast
import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render, object_fixture
from test_animation_catalog import grouped_fixture
from test_reactive_catalog import composed_fixture

from app.catalog.animation import ANIMATION_GROUP_KINDS
from app.compiler import compile_graph
from app.registry import COMPONENT_BY_ID, COMPONENTS, qualifying_component_count
from app.schemas import NodeGraph, SceneConfig, TimelineEvent
from app.validator import validate_graph


def graph(nodes: list[dict], edges: list[dict] | None = None) -> NodeGraph:
    return NodeGraph.model_validate({"nodes": nodes, "edges": edges or []})


def event(node_id: str, start: float = 0, duration: float = 1) -> TimelineEvent:
    return TimelineEvent.model_validate({"nodeId": node_id, "start": start, "duration": duration})


class CompilerTests(unittest.TestCase):
    def test_registry_has_more_than_thirty_real_components(self) -> None:
        self.assertGreaterEqual(len(COMPONENTS), 30)
        self.assertEqual(len(COMPONENTS), len(COMPONENT_BY_ID))

    def test_registry_exposes_a_qualifying_catalog_count(self) -> None:
        self.assertEqual(qualifying_component_count(), len(COMPONENTS) - 1)
        self.assertEqual(COMPONENT_BY_ID["control.delay"]["compatibilityAliasOf"], "animation.wait")

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required for emitted-code fixtures")
    def test_mobject_fixtures_execute_with_pinned_manim_runtime(self) -> None:
        from manim import __version__

        self.assertEqual(__version__, "0.21.0")
        components = [item for item in COMPONENTS
                      if item["executionBehavior"] == "object"
                      and any(port["type"] == "mobject" for port in item["outputs"])]
        for component in components:
            with self.subTest(component=component["id"]):
                fixture_graph, timeline, scene_config = object_fixture(component)
                result = compile_graph(fixture_graph, timeline, scene_config)
                self.assertTrue(result.valid, [issue.message for issue in result.issues])
                code = result.code or ""
                self.assertEqual(code, compile_graph(fixture_graph, timeline, scene_config).code)
                ast.parse(code)
                execute_construct_without_render(code)

    def test_circle_scene_compiles_deterministically(self) -> None:
        scene = graph(
            [
                {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1.25}},
                {"id": "draw", "componentId": "animation.create"},
                {"id": "move", "componentId": "animation.shift", "parameters": {"x": 2, "y": 1}},
            ],
            [
                {"id": "circle-draw", "source": "circle", "target": "draw"},
                {"id": "circle-move", "source": "circle", "target": "move"},
            ],
        )
        timeline = [event("draw", 0, 1.25), event("move", 1.25, 1.5)]
        first = compile_graph(scene, timeline, SceneConfig())
        second = compile_graph(scene, timeline, SceneConfig())
        self.assertTrue(first.valid, [issue.message for issue in first.issues])
        self.assertEqual(first.code, second.code)
        self.assertIn("Circle(radius=1.25", first.code or "")
        self.assertIn("self.play", first.code or "")
        ast.parse(first.code or "")

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_function_bar_plot_respects_the_connected_axes_scale(self) -> None:
        from manim import Axes

        scene = graph([
            {"id": "axes", "componentId": "geometry.axes", "parameters": {"y_min": 0, "y_max": 8, "y_length": 2}},
            {"id": "bars", "componentId": "plot.bar_plot", "parameters": {"values": [4], "labels": ["A"]}},
            {"id": "show_axes", "componentId": "animation.create"},
            {"id": "show_bars", "componentId": "animation.fade_in"},
        ], [
            {"id": "axes-bars", "source": "axes", "target": "bars", "targetHandle": "axes"},
            {"id": "axes-show", "source": "axes", "target": "show_axes"},
            {"id": "bars-show", "source": "bars", "target": "show_bars"},
        ])
        result = compile_graph(scene, [event("show_axes"), event("show_bars", 1)], SceneConfig())
        self.assertTrue(result.valid, result.issues)
        axes, bars = execute_construct_without_render(result.code or "").mobjects
        self.assertIsInstance(axes, Axes)
        self.assertAlmostEqual(bars[0][0].get_top()[1], axes.c2p(0, 4)[1])
        self.assertAlmostEqual(bars[0][0].get_bottom()[1], axes.c2p(0, 0)[1])

    def test_generated_ids_with_punctuation_compile_to_valid_python_names(self) -> None:
        scene = graph(
            [
                {"id": "parabola-main", "componentId": "geometry.function_graph",
                 "parameters": {"expression": "x**2", "x_min": -3, "x_max": 3}},
                {"id": "draw-parabola", "componentId": "animation.create"},
            ],
            [{"id": "parabola-to-draw", "source": "parabola-main", "target": "draw-parabola"}],
        )
        result = compile_graph(scene, [event("draw-parabola")], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        ast.parse(result.code or "")
        self.assertIn("obj_parabola_x2d_main =", result.code or "")
        self.assertIn("Create(obj_parabola_x2d_main", result.code or "")

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required for emitted-code fixtures")
    def test_animation_scene_control_and_value_fixtures_execute(self) -> None:
        for component in COMPONENTS:
            if any(port["type"] == "mobject" for port in component["outputs"]):
                continue
            with self.subTest(component=component["id"]):
                expected_endpoint: tuple[float, float] | None = None
                if component["kind"] in ANIMATION_GROUP_KINDS or component["kind"] == "binding_tracker_expression":
                    fixture = (grouped_fixture(component["id"].split(".")[-1]) if component["kind"] in ANIMATION_GROUP_KINDS
                               else composed_fixture())
                    result = compile_graph(*fixture)
                    self.assertTrue(result.valid, result.issues)
                    self.assertEqual(result.code, compile_graph(*fixture).code)
                    execute_construct_without_render(result.code or "")
                    continue
                if component["kind"] in {"scalar_tracker", "animate_tracker"}:
                    nodes = [
                        {"id": "axes", "componentId": "geometry.axes"},
                        {"id": "value", "componentId": "reactive.scalar_tracker", "parameters": {"value": -1}},
                        {"id": "point", "componentId": "reactive.point_on_graph"},
                        {"id": "show_axes", "componentId": "animation.create"},
                        {"id": "show_point", "componentId": "animation.create"},
                        {"id": "action", "componentId": "animation.animate_tracker", "parameters": {"target_value": 1.25}},
                    ]
                    edges = [
                        {"id": "tracker-action", "source": "value", "target": "action", "sourceHandle": "tracker", "targetHandle": "tracker"},
                        {"id": "tracker-point", "source": "value", "target": "point", "sourceHandle": "tracker", "targetHandle": "tracker"},
                        {"id": "axes-point", "source": "axes", "target": "point", "targetHandle": "axes"},
                        {"id": "axes-show", "source": "axes", "target": "show_axes"},
                        {"id": "point-show", "source": "point", "target": "show_point"},
                    ]
                    timeline = [event("show_axes", 0, 0.5), event("show_point", 0.5, 0.5), event("action", 1, 1)]
                elif component["kind"].startswith("camera_"):
                    nodes = [{"id": "solid", "componentId": "three_d.rectangular_prism"},
                             {"id": "show", "componentId": "animation.fade_in"},
                             {"id": "action", "componentId": component["id"]}]
                    edges = [{"id": "show-solid", "source": "solid", "target": "show"}]
                    if component["inputs"]:
                        nodes.append({"id": "label", "componentId": "typography.text"})
                        edges.append({"id": "pin-label", "source": "label", "target": "action"})
                    timeline = [event("show", 0, 0.5), event("action", 0.5, 0.5)]
                elif component["executionBehavior"] == "animation":
                    if component["kind"] == "transform_matching_tex":
                        nodes = [{"id": "source", "componentId": "typography.math_terms"},
                                 {"id": "target", "componentId": "typography.math_terms"},
                                 {"id": "action", "componentId": component["id"]}]
                        edges = [{"id": "source-action", "source": "source", "target": "action"},
                                 {"id": "target-action", "source": "target", "target": "action",
                                  "targetHandle": "target"}]
                    else:
                        provider_id = {"write": "typography.text", "motion_grow_arrow": "geometry.arrow"}.get(component["kind"], "geometry.square")
                        nodes = [{"id": "target", "componentId": provider_id},
                                 {"id": "action", "componentId": component["id"]}]
                        edges = [] if component["kind"] == "wait" else [{"id": "target-action", "source": "target", "target": "action"}]
                    if any(port["id"] == "target" for port in component["inputs"]) and component["kind"] != "transform_matching_tex":
                        nodes.append({"id": "destination", "componentId": "geometry.line" if component["kind"].startswith("motion_") else "geometry.square"})
                        edges.append({"id": "destination-action", "source": "destination", "target": "action", "targetHandle": "target"})
                    elif component["kind"] == "move_along_path":
                        nodes.append({"id": "path", "componentId": "physics.projectile_path"})
                        edges.append({"id": "path-action", "source": "path", "target": "action", "targetHandle": "path"})
                    timeline = [event("action")]
                elif component["executionBehavior"] == "scene":
                    nodes = [{"id": "scene", "componentId": "scene.create"},
                             {"id": "shape", "componentId": "geometry.circle"},
                             {"id": "action", "componentId": "animation.create"}]
                    edges = [{"id": "shape-action", "source": "shape", "target": "action"}]
                    if component["kind"] != "scene_create":
                        nodes.append({"id": "setting", "componentId": component["id"]})
                        edges.append({"id": "scene-setting", "source": "scene", "target": "setting",
                                      "sourceHandle": "scene", "targetHandle": "scene"})
                    timeline = [event("action")]
                elif component["executionBehavior"] == "control":
                    if component["kind"] == "control_verify_matrix":
                        nodes = [{"id": "control", "componentId": component["id"]},
                                 {"id": "matrix", "componentId": "algebra.matrix_value"},
                                 {"id": "transpose", "componentId": "algebra.matrix_transpose"}]
                        edges = [{"id": "matrix-transpose", "source": "matrix", "target": "transpose",
                                  "sourceHandle": "matrix", "targetHandle": "matrix"},
                                 {"id": "checked-result", "source": "transpose", "target": "control",
                                  "sourceHandle": "calculation", "targetHandle": "calculation"}]
                        timeline = []
                    elif component["kind"] == "control_verify_expression":
                        nodes = [{"id": "control", "componentId": component["id"]}]
                        edges, timeline = [], []
                    elif component["kind"] == "control_verify_tangent":
                        nodes = [{"id": "control", "componentId": component["id"]},
                                 {"id": "axes", "componentId": "geometry.axes", "parameters": {"y_min": -3, "y_max": 3}},
                                 {"id": "graph", "componentId": "geometry.function_graph"},
                                 {"id": "line", "componentId": "geometry.line"}]
                        edges = [{"id": "axes-graph", "source": "axes", "target": "graph", "targetHandle": "axes"},
                                 {"id": "graph-control", "source": "graph", "target": "control",
                                  "sourceHandle": "expression", "targetHandle": "function"},
                                 {"id": "line-control", "source": "line", "target": "control",
                                  "sourceHandle": "line", "targetHandle": "line"}]
                        timeline = []
                    elif component["kind"] in {"control_verify_point", "control_verify_force", "control_verify_path_position"}:
                        providers = ({"point": "geometry.dot", "reference": "geometry.circle"}
                                     if component["kind"] == "control_verify_point" else
                                     {"trajectory": "physics.projectile_path"}
                                     if component["kind"] == "control_verify_path_position" else
                                     {"force": "physics.force", "mass": "physics.mass", "acceleration": "physics.gravity"})
                        nodes = [{"id": "control", "componentId": component["id"]},
                                 *({"id": handle, "componentId": provider} for handle, provider in providers.items())]
                        edges = [{"id": f"{handle}-control", "source": handle, "target": "control",
                                  "sourceHandle": handle, "targetHandle": handle} for handle in providers]
                        timeline = []
                    elif component["kind"] == "wait":
                        nodes = [{"id": "delay", "componentId": component["id"]}]
                        edges = []
                        timeline = [event("delay", 0, 0.25)]
                    elif component["kind"] == "control_repeat":
                        nodes = [{"id": "shape", "componentId": "geometry.circle"},
                                 {"id": "action", "componentId": "animation.indicate"},
                                 {"id": "control", "componentId": component["id"]}]
                        edges = [{"id": "shape-action", "source": "shape", "target": "action"},
                                 {"id": "action-control", "source": "action", "target": "control",
                                  "sourceHandle": "animation", "targetHandle": "animation"}]
                        timeline = [event("action", 0, 1)]
                    else:
                        target_handle = "steps" if component["kind"] == "control_sequence" else "animations"
                        nodes = [{"id": "a", "componentId": "geometry.circle"},
                                 {"id": "b", "componentId": "geometry.square"},
                                 {"id": "show_a", "componentId": "animation.create"},
                                 {"id": "show_b", "componentId": "animation.create"},
                                 {"id": "control", "componentId": component["id"]}]
                        edges = [{"id": "a-show", "source": "a", "target": "show_a"},
                                 {"id": "b-show", "source": "b", "target": "show_b"},
                                 {"id": "first-control", "source": "show_a", "target": "control",
                                  "sourceHandle": "animation", "targetHandle": target_handle},
                                 {"id": "second-control", "source": "show_b", "target": "control",
                                  "sourceHandle": "animation", "targetHandle": target_handle}]
                        second_start = 1 if component["kind"] == "control_sequence" else 0
                        timeline = [event("show_a", 0, 1), event("show_b", second_start, 1)]
                elif component["kind"] in {"algebra_vector_value", "algebra_matrix_value"}:
                    vector = component["kind"] == "algebra_vector_value"
                    port = "vector" if vector else "matrix"
                    consumer = "algebra.draw_vector" if vector else "algebra.unit_square_image"
                    parameters = {"coordinates": [1.25, 0.75]} if vector else {"entries": [[2, 1], [1, -1]]}
                    nodes = [{"id": "value", "componentId": component["id"], "parameters": parameters},
                             {"id": "result", "componentId": consumer},
                             {"id": "action", "componentId": "animation.create"}]
                    edges = [{"id": "value-result", "source": "value", "target": "result", "sourceHandle": port, "targetHandle": port},
                             {"id": "result-action", "source": "result", "target": "action"}]
                    timeline = [event("action")]
                    if vector:
                        expected_endpoint = (1.25, 0.75)
                elif component["kind"].startswith("mechanics_"):
                    handle = component["outputs"][0]["id"]
                    consumer = "physics.quantity_arrow"
                    if handle == "energy":
                        consumer = "physics.energy_bar_chart"
                        handle = "kinetic" if component["kind"] == "mechanics_kinetic_energy" else "potential"
                    fixture = object_fixture(COMPONENT_BY_ID[consumer], providers={handle: component["id"]})
                    result = compile_graph(*fixture)
                    self.assertTrue(result.valid, result.issues)
                    self.assertEqual(result.code, compile_graph(*fixture).code)
                    execute_construct_without_render(result.code or "")
                    continue
                elif component["category"] == "Physics":
                    path_defaults = {"x0": 1, "y0": 2, "vx": 2, "vy": 1, "ax": 0, "ay": -2, "duration": 1}
                    nodes = [{"id": "path", "componentId": "physics.kinematic_path", "parameters": path_defaults},
                             {"id": "action", "componentId": "animation.create"}]
                    edges = [{"id": "path-action", "source": "path", "target": "action"}]
                    timeline = [event("action")]
                    direct_cases = {
                        "position_value": ("position", {"x": -2, "y": 3}, (0, 3)),
                        "velocity_value": ("velocity", {"x": 3, "y": 4}, (4, 5)),
                        "acceleration_value": ("acceleration", {"x": 2, "y": -4}, (4, 1)),
                        "gravity_vector": ("acceleration", {"g": 4}, (3, 1)),
                    }
                    if component["kind"] in direct_cases:
                        port, parameters, expected_endpoint = direct_cases[component["kind"]]
                        nodes.append({"id": "value", "componentId": component["id"], "parameters": parameters})
                    else:
                        self.assertIn(component["kind"], {"force_vector", "mass_value", "force_to_acceleration"})
                        port, expected_endpoint = "acceleration", (4, 1)
                        nodes.extend([
                            {"id": "force", "componentId": "physics.force", "parameters": {"x": 4, "y": -8}},
                            {"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}},
                            {"id": "value", "componentId": "physics.force_to_acceleration"},
                        ])
                        edges.extend([
                            {"id": "force-value", "source": "force", "target": "value", "sourceHandle": "force", "targetHandle": "force"},
                            {"id": "mass-value", "source": "mass", "target": "value", "sourceHandle": "mass", "targetHandle": "mass"},
                        ])
                    edges.append({"id": "value-path", "source": "value", "target": "path", "sourceHandle": port, "targetHandle": port})
                else:
                    self.fail(f"No executable fixture for {component['id']}")
                fixture_graph, config = graph(nodes, edges), SceneConfig()
                result = compile_graph(fixture_graph, timeline, config)
                self.assertTrue(result.valid, [issue.message for issue in result.issues])
                code = result.code or ""
                self.assertEqual(code, compile_graph(fixture_graph, timeline, config).code)
                runtime_scene = execute_construct_without_render(code)
                if expected_endpoint is not None:
                    actual_x, actual_y = runtime_scene.mobjects[0].get_end()[:2]
                    self.assertAlmostEqual(actual_x, expected_endpoint[0])
                    self.assertAlmostEqual(actual_y, expected_endpoint[1])
                if component["kind"] == "algebra_matrix_value":
                    vertices = runtime_scene.mobjects[0][1].get_vertices()
                    self.assertEqual(vertices[:, :2].tolist(), [[0, 0], [2, 1], [3, 0], [1, -1]])
                if component["kind"] in {"scalar_tracker", "animate_tracker"}:
                    from manim import Axes, Dot

                    axes = next(item for item in runtime_scene.mobjects if isinstance(item, Axes))
                    point = next(item for item in runtime_scene.mobjects if isinstance(item, Dot))
                    actual_x, actual_y = axes.p2c(point.get_center())[:2]
                    self.assertAlmostEqual(actual_x, 1.25)
                    self.assertAlmostEqual(actual_y, 1.25 ** 2)

    def test_scene_configuration_chain_overrides_render_configuration(self) -> None:
        scene = graph([
            {"id": "scene", "componentId": "scene.create"},
            {"id": "camera", "componentId": "scene.configure_camera", "parameters": {"frame_width": 18, "frame_height": 10}},
            {"id": "background", "componentId": "scene.set_background", "parameters": {"background": "#182430"}},
            {"id": "resolution", "componentId": "scene.configure_resolution", "parameters": {"pixel_width": 640, "pixel_height": 360}},
            {"id": "frame_rate", "componentId": "scene.set_frame_rate", "parameters": {"frame_rate": 24}},
            {"id": "circle", "componentId": "geometry.circle"},
            {"id": "draw", "componentId": "animation.create"},
        ], [
            {"id": "scene-camera", "source": "scene", "target": "camera", "sourceHandle": "scene", "targetHandle": "scene"},
            {"id": "camera-background", "source": "camera", "target": "background", "sourceHandle": "scene", "targetHandle": "scene"},
            {"id": "background-resolution", "source": "background", "target": "resolution", "sourceHandle": "scene", "targetHandle": "scene"},
            {"id": "resolution-frame-rate", "source": "resolution", "target": "frame_rate", "sourceHandle": "scene", "targetHandle": "scene"},
            {"id": "circle-draw", "source": "circle", "target": "draw"},
        ])
        result = compile_graph(scene, [event("draw")], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("config.frame_width = 18.0", result.code or "")
        self.assertIn("config.frame_height = 10.0", result.code or "")
        self.assertIn("config.pixel_width = 640", result.code or "")
        self.assertIn("config.pixel_height = 360", result.code or "")
        self.assertIn("config.frame_rate = 24", result.code or "")
        self.assertIn("ManimColor('#182430')", result.code or "")
        ast.parse(result.code or "")

    def test_scene_settings_require_one_connected_root_chain(self) -> None:
        disconnected = graph([
            {"id": "scene", "componentId": "scene.create"},
            {"id": "background", "componentId": "scene.set_background"},
        ])
        outcome = validate_graph(disconnected, [])
        self.assertTrue(any(issue.code == "port.required" for issue in outcome.issues))
        self.assertTrue(any(issue.code == "scene.disconnected" for issue in outcome.issues))

        missing_root = graph([{"id": "background", "componentId": "scene.set_background"}])
        missing_root_outcome = validate_graph(missing_root, [])
        self.assertTrue(any(issue.code == "scene.root" for issue in missing_root_outcome.issues))

    def test_scene_resolution_must_include_both_pixel_dimensions(self) -> None:
        with self.assertRaisesRegex(ValueError, "configured together"):
            SceneConfig.model_validate({"pixelWidth": 640})

    def test_bad_parameter_and_port_type_are_rejected(self) -> None:
        invalid = graph(
            [
                {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": -1}},
                {"id": "draw", "componentId": "animation.create"},
                {"id": "move", "componentId": "animation.shift"},
            ],
            [
                {"id": "circle-draw", "source": "circle", "target": "draw"},
                {"id": "e", "source": "draw", "target": "move", "sourceHandle": "animation"},
            ],
        )
        result = validate_graph(invalid, [event("draw"), event("move", 1)])
        codes = {issue.code for issue in result.issues}
        self.assertIn("parameter.invalid", codes)
        self.assertIn("edge.type_mismatch", codes)

    def test_circle_cannot_be_connected_to_function_graph_axes_input(self) -> None:
        scene = graph([
            {"id": "circle", "componentId": "geometry.circle"},
            {"id": "plot", "componentId": "geometry.function_graph"},
        ], [
            {"id": "circle-axes", "source": "circle", "target": "plot",
             "sourceHandle": "object", "targetHandle": "axes"},
        ])

        outcome = validate_graph(scene, [])

        self.assertFalse(outcome.valid)
        self.assertTrue(any(issue.code == "edge.capability_mismatch" and issue.edge_id == "circle-axes"
                            for issue in outcome.issues))

    def test_axes_can_be_connected_to_function_graph_axes_input(self) -> None:
        scene = graph([
            {"id": "axes", "componentId": "geometry.axes"},
            {"id": "plot", "componentId": "geometry.function_graph"},
        ], [
            {"id": "axes-plot", "source": "axes", "target": "plot",
             "sourceHandle": "object", "targetHandle": "axes"},
        ])

        outcome = validate_graph(scene, [])

        self.assertTrue(outcome.valid, [issue.message for issue in outcome.issues])

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_function_graph_can_plot_an_exact_expression_with_an_undefined_point(self) -> None:
        from math import sin

        import numpy as np

        for start, subpaths in [(-2, 2), (0, 1)]:
            with self.subTest(start=start):
                scene = graph([
                    {"id": "axes", "componentId": "geometry.axes"},
                    {"id": "curve", "componentId": "geometry.function_graph",
                     "parameters": {"expression": "sin(x)/x", "x_min": start, "x_max": 2, "discontinuities": [0]}},
                    {"id": "draw", "componentId": "animation.create"},
                ], [
                    {"id": "axes-curve", "source": "axes", "target": "curve", "targetHandle": "axes"},
                    {"id": "curve-draw", "source": "curve", "target": "draw"},
                ])
                result = compile_graph(scene, [event("draw")], SceneConfig())
                self.assertTrue(result.valid, result.issues)
                with np.errstate(divide="raise", invalid="raise"):
                    (curve,) = execute_construct_without_render(result.code or "").mobjects
                self.assertEqual(len(curve.get_subpaths()), subpaths)
                self.assertTrue(np.isfinite(curve.points).all())
                self.assertAlmostEqual(curve.underlying_function(0.2), sin(0.2) / 0.2)
                with np.errstate(divide="raise", invalid="raise"), self.assertRaises(FloatingPointError):
                    curve.underlying_function(0.0)

    def test_matchable_math_terms_transform_term_by_term(self) -> None:
        scene = graph([
            {"id": "left", "componentId": "typography.math_terms",
             "parameters": {"terms": ["x^2", "+", "y^2", "=", "1"]}},
            {"id": "right", "componentId": "typography.math_terms",
             "parameters": {"terms": ["y^2", "=", "1", "-", "x^2"]}},
            {"id": "transform", "componentId": "animation.transform_matching_tex"},
        ], [
            {"id": "left-source", "source": "left", "target": "transform", "targetHandle": "object"},
            {"id": "right-target", "source": "right", "target": "transform", "targetHandle": "target"},
        ])

        result = compile_graph(scene, [event("transform")], SceneConfig())

        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("MathTex(*['x^2', '+', 'y^2', '=', '1']", result.code or "")
        self.assertIn("TransformMatchingTex(obj_left, obj_right", result.code or "")
        self.assertIn("        self.add(obj_left)\n", result.code or "")
        ast.parse(result.code or "")

    def test_tracker_drives_a_point_and_a_changing_secant(self) -> None:
        scene = graph([
            {"id": "axes", "componentId": "geometry.axes"},
            {"id": "curve", "componentId": "geometry.function_graph"},
            {"id": "tracker", "componentId": "reactive.scalar_tracker", "parameters": {"value": -2}},
            {"id": "point", "componentId": "reactive.point_on_graph", "parameters": {"expression": "x**2"}},
            {"id": "secant", "componentId": "reactive.secant_line", "parameters": {"expression": "x**2", "delta": 0.75}},
            {"id": "show_curve", "componentId": "animation.create"},
            {"id": "show_point", "componentId": "animation.create"},
            {"id": "show_secant", "componentId": "animation.create"},
            {"id": "animate_tracker", "componentId": "animation.animate_tracker", "parameters": {"target_value": 2}},
        ], [
            {"id": "axes-curve", "source": "axes", "target": "curve", "targetHandle": "axes"},
            {"id": "axes-point", "source": "axes", "target": "point", "targetHandle": "axes"},
            {"id": "tracker-point", "source": "tracker", "target": "point", "sourceHandle": "tracker", "targetHandle": "tracker"},
            {"id": "axes-secant", "source": "axes", "target": "secant", "targetHandle": "axes"},
            {"id": "tracker-secant", "source": "tracker", "target": "secant", "sourceHandle": "tracker", "targetHandle": "tracker"},
            {"id": "curve-show", "source": "curve", "target": "show_curve"},
            {"id": "point-show", "source": "point", "target": "show_point"},
            {"id": "secant-show", "source": "secant", "target": "show_secant"},
            {"id": "tracker-animate", "source": "tracker", "target": "animate_tracker", "sourceHandle": "tracker", "targetHandle": "tracker"},
        ])

        result = compile_graph(scene, [event("show_curve"), event("show_point"),
                                       event("show_secant"), event("animate_tracker")], SceneConfig())

        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("ValueTracker(-2.0)", result.code or "")
        self.assertIn("always_redraw", result.code or "")
        self.assertIn(".animate.set_value(2.0)", result.code or "")
        ast.parse(result.code or "")

    def test_matrix_animation_transforms_grid_and_basis_vectors_together(self) -> None:
        scene = graph([
            {"id": "basis", "componentId": "algebra.basis_scene"},
            {"id": "show", "componentId": "animation.create"},
            {"id": "transform", "componentId": "animation.apply_matrix",
             "parameters": {"matrix": [[1, 1], [0, 1]]}},
        ], [
            {"id": "basis-show", "source": "basis", "target": "show"},
            {"id": "basis-transform", "source": "basis", "target": "transform"},
        ])

        result = compile_graph(scene, [event("show"), event("transform", 1)], SceneConfig())

        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("NumberPlane(", result.code or "")
        self.assertIn("ApplyMatrix([[1.0, 1.0], [0.0, 1.0]]", result.code or "")
        ast.parse(result.code or "")

    def test_reactive_expressions_and_matrix_transforms_are_bounded(self) -> None:
        unsafe_expression = graph([
            {"id": "axes", "componentId": "geometry.axes"},
            {"id": "tracker", "componentId": "reactive.scalar_tracker"},
            {"id": "point", "componentId": "reactive.point_on_graph",
             "parameters": {"expression": "x**100000"}},
        ], [
            {"id": "axes-point", "source": "axes", "target": "point", "targetHandle": "axes"},
            {"id": "tracker-point", "source": "tracker", "target": "point",
             "sourceHandle": "tracker", "targetHandle": "tracker"},
        ])
        invalid_matrix = graph([
            {"id": "shape", "componentId": "geometry.circle"},
            {"id": "transform", "componentId": "animation.apply_matrix",
             "parameters": {"matrix": [[1, 6], [0, 1]]}},
        ], [{"id": "shape-transform", "source": "shape", "target": "transform"}])

        expression_outcome = validate_graph(unsafe_expression, [])
        matrix_outcome = validate_graph(invalid_matrix, [event("transform")])

        self.assertTrue(any(issue.code == "parameter.invalid" for issue in expression_outcome.issues))
        self.assertTrue(any(issue.code == "parameter.invalid" for issue in matrix_outcome.issues))

    def test_unsafe_function_expression_is_rejected(self) -> None:
        scene = graph([
            {"id": "plot", "componentId": "geometry.function_graph", "parameters": {"expression": "__import__('os').system('whoami')"}},
            {"id": "show", "componentId": "animation.create"},
        ], [{"id": "plot-show", "source": "plot", "target": "show"}])
        result = validate_graph(scene, [event("show")])
        self.assertFalse(result.valid)
        self.assertTrue(any(issue.code == "parameter.invalid" for issue in result.issues))

    def test_parallel_events_with_shared_start_compile_as_animation_group(self) -> None:
        scene = graph([
            {"id": "a", "componentId": "geometry.circle"},
            {"id": "b", "componentId": "geometry.square"},
            {"id": "show_a", "componentId": "animation.create"},
            {"id": "show_b", "componentId": "animation.create"},
        ], [
            {"id": "a-show", "source": "a", "target": "show_a"},
            {"id": "b-show", "source": "b", "target": "show_b"},
        ])
        result = compile_graph(scene, [event("show_a", 0, 1), event("show_b", 0, 2)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("AnimationGroup", result.code or "")

    def test_control_sequence_validates_order_from_connected_inputs(self) -> None:
        scene = graph([
            {"id": "a", "componentId": "geometry.circle"},
            {"id": "b", "componentId": "geometry.square"},
            {"id": "show_a", "componentId": "animation.create"},
            {"id": "show_b", "componentId": "animation.create"},
            {"id": "sequence", "componentId": "control.sequence"},
        ], [
            {"id": "a-show", "source": "a", "target": "show_a"},
            {"id": "b-show", "source": "b", "target": "show_b"},
            {"id": "first-step", "source": "show_a", "target": "sequence", "sourceHandle": "animation", "targetHandle": "steps"},
            {"id": "second-step", "source": "show_b", "target": "sequence", "sourceHandle": "animation", "targetHandle": "steps"},
        ])
        valid = compile_graph(scene, [event("show_a", 0, 1), event("show_b", 1, 1)], SceneConfig())
        self.assertTrue(valid.valid, [issue.message for issue in valid.issues])
        self.assertLess(valid.code.index("self.play(Create(obj_a"), valid.code.index("self.play(Create(obj_b"))
        invalid = validate_graph(scene, [event("show_a", 0, 1), event("show_b", 0.5, 1)])
        self.assertTrue(any(issue.code == "control.sequence_order" for issue in invalid.issues))

    def test_control_parallel_requires_matching_start_times(self) -> None:
        scene = graph([
            {"id": "a", "componentId": "geometry.circle"},
            {"id": "b", "componentId": "geometry.square"},
            {"id": "show_a", "componentId": "animation.create"},
            {"id": "show_b", "componentId": "animation.create"},
            {"id": "parallel", "componentId": "control.parallel"},
        ], [
            {"id": "a-show", "source": "a", "target": "show_a"},
            {"id": "b-show", "source": "b", "target": "show_b"},
            {"id": "a-parallel", "source": "show_a", "target": "parallel", "sourceHandle": "animation", "targetHandle": "animations"},
            {"id": "b-parallel", "source": "show_b", "target": "parallel", "sourceHandle": "animation", "targetHandle": "animations"},
        ])
        valid = compile_graph(scene, [event("show_a", 0), event("show_b", 0)], SceneConfig())
        self.assertTrue(valid.valid, [issue.message for issue in valid.issues])
        self.assertIn("AnimationGroup", valid.code or "")
        invalid = validate_graph(scene, [event("show_a", 0), event("show_b", 0.5)])
        self.assertTrue(any(issue.code == "control.parallel_start" for issue in invalid.issues))

    def test_control_repeat_compiles_transient_animation_as_succession(self) -> None:
        scene = graph([
            {"id": "shape", "componentId": "geometry.circle"},
            {"id": "pulse", "componentId": "animation.indicate"},
            {"id": "repeat", "componentId": "control.repeat", "parameters": {"count": 3}},
        ], [
            {"id": "shape-pulse", "source": "shape", "target": "pulse"},
            {"id": "pulse-repeat", "source": "pulse", "target": "repeat", "sourceHandle": "animation", "targetHandle": "animation"},
        ])
        result = compile_graph(scene, [event("pulse", 0, 1.2)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertEqual((result.code or "").count("Indicate(obj_shape, run_time=0.4"), 3)
        self.assertIn("Succession(", result.code or "")
        ast.parse(result.code or "")

    def test_control_repeat_rejects_non_transient_animations(self) -> None:
        scene = graph([
            {"id": "shape", "componentId": "geometry.circle"},
            {"id": "move", "componentId": "animation.shift"},
            {"id": "repeat", "componentId": "control.repeat"},
        ], [
            {"id": "shape-move", "source": "shape", "target": "move"},
            {"id": "move-repeat", "source": "move", "target": "repeat", "sourceHandle": "animation", "targetHandle": "animation"},
        ])
        result = validate_graph(scene, [event("move")])
        self.assertTrue(any(issue.code == "control.repeat_unsupported" for issue in result.issues))

    def test_timeline_easing_compiles_to_a_registered_rate_function(self) -> None:
        scene = graph([
            {"id": "shape", "componentId": "geometry.circle"},
            {"id": "move", "componentId": "animation.shift", "parameters": {"x": 2, "y": 0}},
        ], [{"id": "shape-move", "source": "shape", "target": "move"}])
        timeline = [TimelineEvent.model_validate({"nodeId": "move", "start": 0, "duration": 1, "easing": "ease_in_sine"})]
        result = compile_graph(scene, timeline, SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("set_rate_func(rate_functions.ease_in_sine)", result.code or "")
        ast.parse(result.code or "")

    def test_projectile_path_rejects_non_linear_easing(self) -> None:
        scene = graph([
            {"id": "path", "componentId": "physics.projectile_path"},
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "travel", "componentId": "animation.move_along_path"},
        ], [
            {"id": "dot-travel", "source": "dot", "target": "travel"},
            {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
        ])
        outcome = validate_graph(scene, [TimelineEvent.model_validate({
            "nodeId": "travel", "start": 0, "duration": 2, "easing": "smooth",
        })])
        self.assertTrue(any(issue.code == "timeline.physics_easing" for issue in outcome.issues))

    def test_projectile_motion_uses_analytic_time_and_nonzero_height(self) -> None:
        scene = graph([
            {"id": "path", "componentId": "physics.projectile_path", "parameters": {"speed": 6, "angle_degrees": 40, "gravity": 9.81, "initial_height": 2}},
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "show_path", "componentId": "animation.create"},
            {"id": "travel", "componentId": "animation.move_along_path"},
        ], [
            {"id": "path-show", "source": "path", "target": "show_path"},
            {"id": "dot-travel", "source": "dot", "target": "travel"},
            {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
        ])
        result = compile_graph(scene, [event("show_path"), event("travel", 1, 2.4)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("UpdateFromAlphaFunc", result.code or "")
        self.assertIn("rate_func=rate_functions.linear", result.code or "")
        self.assertIn("np.sqrt", result.code or "")
        ast.parse(result.code or "")

    def test_constant_acceleration_path_uses_position_equations(self) -> None:
        scene = graph([
            {"id": "path", "componentId": "physics.kinematic_path", "parameters": {
                "x0": 1, "y0": 2, "vx": 3, "vy": 4, "ax": 0, "ay": -10, "duration": 2,
            }},
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "travel", "componentId": "animation.move_along_path"},
        ], [
            {"id": "dot-travel", "source": "dot", "target": "travel"},
            {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
        ])
        result = compile_graph(scene, [event("travel", 0, 1)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("0.5 * -10.0 * (alpha * 2.0)**2", result.code or "")
        self.assertIn("UpdateFromAlphaFunc", result.code or "")
        ast.parse(result.code or "")

    def test_typed_physics_vectors_and_force_mass_feed_kinematic_path(self) -> None:
        scene = graph([
            {"id": "position", "componentId": "physics.position", "parameters": {"x": 1, "y": 2}},
            {"id": "velocity", "componentId": "physics.velocity", "parameters": {"x": 3, "y": 4}},
            {"id": "force", "componentId": "physics.force", "parameters": {"x": 0, "y": -20}},
            {"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}},
            {"id": "acceleration", "componentId": "physics.force_to_acceleration"},
            {"id": "path", "componentId": "physics.kinematic_path", "parameters": {"duration": 2}},
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "travel", "componentId": "animation.move_along_path"},
        ], [
            {"id": "position-path", "source": "position", "target": "path", "sourceHandle": "position", "targetHandle": "position"},
            {"id": "velocity-path", "source": "velocity", "target": "path", "sourceHandle": "velocity", "targetHandle": "velocity"},
            {"id": "force-acceleration", "source": "force", "target": "acceleration", "sourceHandle": "force", "targetHandle": "force"},
            {"id": "mass-acceleration", "source": "mass", "target": "acceleration", "sourceHandle": "mass", "targetHandle": "mass"},
            {"id": "acceleration-path", "source": "acceleration", "target": "path", "sourceHandle": "acceleration", "targetHandle": "acceleration"},
            {"id": "dot-travel", "source": "dot", "target": "travel"},
            {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
        ])
        result = compile_graph(scene, [event("travel", 0, 2)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("obj_acceleration = obj_force / obj_mass", result.code or "")
        self.assertIn("obj_position[0] + obj_velocity[0]", result.code or "")
        self.assertIn("0.5 * obj_acceleration[1]", result.code or "")
        self.assertLess((result.code or "").index("obj_force ="), (result.code or "").index("obj_acceleration ="))
        ast.parse(result.code or "")

    def test_physics_dimensions_reject_mismatched_connections(self) -> None:
        scene = graph([
            {"id": "velocity", "componentId": "physics.velocity"},
            {"id": "path", "componentId": "physics.kinematic_path"},
        ], [{"id": "wrong-dimension", "source": "velocity", "target": "path",
             "sourceHandle": "velocity", "targetHandle": "position"}])
        outcome = validate_graph(scene, [])
        self.assertTrue(any(issue.code == "edge.type_mismatch" for issue in outcome.issues))

    def test_spring_path_uses_mass_and_stiffness_for_analytic_motion(self) -> None:
        scene = graph([
            {"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}},
            {"id": "path", "componentId": "physics.spring_path", "parameters": {
                "spring_constant": 8, "displacement": 1.5, "initial_velocity": 0.5, "duration": 4,
            }},
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "travel", "componentId": "animation.move_along_path"},
        ], [
            {"id": "mass-path", "source": "mass", "target": "path", "sourceHandle": "mass", "targetHandle": "mass"},
            {"id": "dot-travel", "source": "dot", "target": "travel"},
            {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
        ])
        result = compile_graph(scene, [event("travel", 0, 4)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("np.sqrt(8.0 / obj_mass)", result.code or "")
        self.assertIn("1.5 * np.cos(np.sqrt(8.0 / obj_mass) * t)", result.code or "")
        self.assertIn("(0.5 / np.sqrt(8.0 / obj_mass)) * np.sin(np.sqrt(8.0 / obj_mass) * t)", result.code or "")
        self.assertIn("UpdateFromAlphaFunc", result.code or "")
        ast.parse(result.code or "")

    def test_harmonic_oscillation_path_uses_frequency_and_phase(self) -> None:
        scene = graph([
            {"id": "path", "componentId": "physics.oscillation_path", "parameters": {
                "center_x": 1.5, "center_y": -0.5, "amplitude": 2, "frequency": 0.5, "phase": 0.25, "duration": 4,
            }},
            {"id": "dot", "componentId": "geometry.dot"},
            {"id": "travel", "componentId": "animation.move_along_path"},
        ], [
            {"id": "dot-travel", "source": "dot", "target": "travel"},
            {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
        ])
        result = compile_graph(scene, [event("travel", 0, 4)], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("2.0 * np.cos((2 * PI * 0.5 * (alpha * 4.0) + 0.25))", result.code or "")
        self.assertIn("ParametricFunction", result.code or "")
        ast.parse(result.code or "")

    def test_replacement_transform_compiles_to_the_registered_manim_operation(self) -> None:
        scene = graph([
            {"id": "source", "componentId": "geometry.circle"},
            {"id": "target", "componentId": "geometry.square"},
            {"id": "replace", "componentId": "animation.replacement_transform"},
        ], [
            {"id": "source-in", "source": "source", "target": "replace", "targetHandle": "object"},
            {"id": "target-in", "source": "target", "target": "replace", "targetHandle": "target"},
        ])
        result = compile_graph(scene, [event("replace")], SceneConfig())
        self.assertTrue(result.valid, [issue.message for issue in result.issues])
        self.assertIn("ReplacementTransform(obj_source, obj_target", result.code or "")
        ast.parse(result.code or "")

    def test_analytic_physics_paths_reject_nonlinear_timeline_easing(self) -> None:
        for component_id in ("physics.kinematic_path", "physics.oscillation_path", "physics.spring_path"):
            with self.subTest(component=component_id):
                nodes = [
                    {"id": "path", "componentId": component_id},
                    {"id": "dot", "componentId": "geometry.dot"},
                    {"id": "travel", "componentId": "animation.move_along_path"},
                ]
                edges = [
                    {"id": "dot-travel", "source": "dot", "target": "travel"},
                    {"id": "path-travel", "source": "path", "target": "travel", "targetHandle": "path"},
                ]
                if component_id == "physics.spring_path":
                    nodes.append({"id": "mass", "componentId": "physics.mass"})
                    edges.append({"id": "mass-path", "source": "mass", "target": "path", "sourceHandle": "mass", "targetHandle": "mass"})
                scene = graph(nodes, edges)
                outcome = validate_graph(scene, [TimelineEvent.model_validate({
                    "nodeId": "travel", "start": 0, "duration": 1, "easing": "smooth",
                })])
                self.assertTrue(any(issue.code == "timeline.physics_easing" for issue in outcome.issues))

    def test_partial_timeline_overlap_has_actionable_error(self) -> None:
        scene = graph([
            {"id": "shape", "componentId": "geometry.circle"},
            {"id": "a", "componentId": "animation.create"},
            {"id": "b", "componentId": "animation.fade_in"},
        ], [
            {"id": "a-shape", "source": "shape", "target": "a"},
            {"id": "b-shape", "source": "shape", "target": "b"},
        ])
        result = validate_graph(scene, [event("a", 0, 2), event("b", 1, 2)])
        issue = next(issue for issue in result.issues if issue.code == "timeline.resource_conflict")
        self.assertEqual((issue.target_id, issue.start, issue.end), ("shape", 1, 2))
        self.assertTrue(issue.resolution)


if __name__ == "__main__":
    unittest.main()
