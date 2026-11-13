from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render, object_fixture

from app.compiler import compile_graph
from app.registry import COMPONENT_BY_ID
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def three_d_point_fixture() -> tuple[NodeGraph, list[TimelineEvent], SceneConfig]:
    graph = NodeGraph.model_validate({
        "nodes": [
            {"id": "axes", "componentId": "three_d.axes", "parameters": {
                "x_min": -4, "x_max": 4, "x_length": 8,
                "y_min": -2, "y_max": 2, "y_length": 2,
                "z_min": -3, "z_max": 3, "z_length": 3,
            }},
            {"id": "point", "componentId": "three_d.point", "parameters": {"point": [1, 1, 2]}},
            {"id": "draw_axes", "componentId": "animation.create"},
            {"id": "draw_point", "componentId": "animation.fade_in"},
        ],
        "edges": [
            {"id": "axes-point", "source": "axes", "target": "point", "targetHandle": "axes"},
            {"id": "show-axes", "source": "axes", "target": "draw_axes"},
            {"id": "show-point", "source": "point", "target": "draw_point"},
        ],
    })
    timeline = [TimelineEvent.model_validate({"nodeId": name, "start": index * 0.5, "duration": 0.5})
                for index, name in enumerate(("draw_axes", "draw_point"))]
    return graph, timeline, SceneConfig()


class ThreeDCatalogTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_point_uses_the_connected_axes_scale_in_all_three_dimensions(self) -> None:
        import numpy as np
        from manim import ThreeDAxes, ThreeDScene

        result = compile_graph(*three_d_point_fixture())
        self.assertTrue(result.valid, result.issues)
        scene = execute_construct_without_render(result.code or "")
        self.assertIsInstance(scene, ThreeDScene)
        axes, point = scene.mobjects
        self.assertIsInstance(axes, ThreeDAxes)
        np.testing.assert_allclose(point.get_center() - axes.c2p(0, 0, 0), [1, 0.5, 1], atol=1e-8)

    def test_flat_axes_cannot_feed_a_3d_point(self) -> None:
        graph, timeline, config = three_d_point_fixture()
        graph.nodes[0].component_id = "geometry.axes"
        graph.nodes[0].parameters.clear()
        result = compile_graph(graph, timeline, config)
        self.assertFalse(result.valid)
        self.assertTrue(any(issue.code == "edge.capability_mismatch" and issue.edge_id == "axes-point"
                            for issue in result.issues), result.issues)

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_camera_move_schedules_in_a_three_d_scene_and_changes_view_angle(self) -> None:
        import math

        from manim import ThreeDScene

        graph, timeline, config = three_d_point_fixture()
        graph.nodes.append(NodeGraph.model_validate({"nodes": [{
            "id": "orbit", "componentId": "camera.move", "parameters": {"phi_degrees": 72, "theta_degrees": 35, "zoom": 1.2},
        }]}).nodes[0])
        timeline.append(TimelineEvent.model_validate({"nodeId": "orbit", "start": 1, "duration": 1}))
        result = compile_graph(graph, timeline, config)
        self.assertTrue(result.valid, result.issues)
        scene = execute_construct_without_render(result.code or "")
        self.assertIsInstance(scene, ThreeDScene)
        self.assertAlmostEqual(scene.camera.get_phi(), math.radians(72))
        self.assertAlmostEqual(scene.camera.get_theta(), math.radians(35))
        self.assertAlmostEqual(scene.camera.get_zoom(), 1.2)

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_tangent_plane_matches_the_partial_derivatives_of_the_connected_surface(self) -> None:
        from manim import Polygon

        graph, timeline, config = object_fixture(COMPONENT_BY_ID["three_d.tangent_plane"])
        graph.nodes[0].parameters.update(point=[0.5, -0.25], extent=0.4)
        next(node for node in graph.nodes if node.component_id == "three_d.height_surface").parameters.update(
            expression="x**2 - 2*y**2 + x*y",
        )
        result = compile_graph(graph, timeline, config)
        self.assertTrue(result.valid, result.issues)
        face = next(mobject for mobject in execute_construct_without_render(result.code or "").mobjects
                    if isinstance(mobject, Polygon))
        for x, y, z in face.get_vertices() / 0.75:  # The fixture axes use 4.5 scene units per 6 data units.
            self.assertAlmostEqual(z, 0.75 * (x - 0.5) + 1.5 * (y + 0.25), places=6)
