from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_graph
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def composed_fixture():
    nodes = [
        {"id": "source", "componentId": "reactive.scalar_tracker", "parameters": {"value": 1}},
        {"id": "calc", "componentId": "reactive.tracker_expression", "parameters": {"expression": "2*a + 1"}},
        {"id": "point", "componentId": "reactive.parametric_point", "parameters": {"x_expression": "t/2", "y_expression": "t/4"}},
        {"id": "show", "componentId": "animation.fade_in"},
        {"id": "animate", "componentId": "animation.animate_tracker", "parameters": {"target_value": 3}},
    ]
    edges = [
        {"id": "source-calc", "source": "source", "sourceHandle": "tracker", "target": "calc", "targetHandle": "left"},
        {"id": "calc-point", "source": "calc", "sourceHandle": "tracker", "target": "point", "targetHandle": "tracker"},
        {"id": "show-point", "source": "point", "target": "show"},
        {"id": "animate-source", "source": "source", "sourceHandle": "tracker", "target": "animate", "targetHandle": "tracker"},
    ]
    timeline = [TimelineEvent.model_validate({"nodeId": node_id, "start": i, "duration": 1})
                for i, node_id in enumerate(("show", "animate"))]
    return NodeGraph.model_validate({"nodes": nodes, "edges": edges}), timeline, SceneConfig()


class ReactiveCatalogTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_calculated_tracker_propagates_during_an_animation(self) -> None:
        import numpy as np
        from manim import Dot

        result = compile_graph(*composed_fixture())
        self.assertTrue(result.valid, result.issues)
        scene = execute_construct_without_render(result.code or "")
        dot = next(obj for obj in scene.mobjects if isinstance(obj, Dot))
        np.testing.assert_allclose(dot.get_center(), [3.5, 1.75, 0], atol=1e-6)

    def test_calculated_tracker_cannot_be_animated_directly(self) -> None:
        graph, timeline, config = composed_fixture()
        graph.edges[-1].source = "calc"
        result = compile_graph(graph, timeline, config)
        self.assertTrue(any(issue.code == "edge.capability_mismatch" and issue.edge_id == "animate-source"
                            for issue in result.issues), result.issues)
