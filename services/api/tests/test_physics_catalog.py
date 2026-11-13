from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_graph
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def net_force_fixture():
    nodes = [
        {"id": "first", "componentId": "physics.force", "parameters": {"x": 4, "y": 2}},
        {"id": "second", "componentId": "physics.force", "parameters": {"x": -2, "y": 4}},
        {"id": "net", "componentId": "physics.net_force"},
        {"id": "arrow", "componentId": "physics.quantity_arrow", "parameters": {"scale": 0.5, "origin": [-2, -1]}},
        {"id": "show", "componentId": "animation.fade_in"},
    ]
    edges = [
        {"id": "first-net", "source": "first", "target": "net", "sourceHandle": "force", "targetHandle": "forces"},
        {"id": "second-net", "source": "second", "target": "net", "sourceHandle": "force", "targetHandle": "forces"},
        {"id": "net-arrow", "source": "net", "target": "arrow", "sourceHandle": "force", "targetHandle": "force"},
        {"id": "arrow-show", "source": "arrow", "target": "show"},
    ]
    timeline = [TimelineEvent.model_validate({"nodeId": "show", "start": 0, "duration": 0.5})]
    return NodeGraph.model_validate({"nodes": nodes, "edges": edges}), timeline, SceneConfig()


class PhysicsCatalogTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_net_force_draws_the_sum_at_the_configured_scale(self) -> None:
        import numpy as np

        result = compile_graph(*net_force_fixture())
        self.assertTrue(result.valid, result.issues)
        diagram, = execute_construct_without_render(result.code or "").mobjects
        np.testing.assert_allclose(diagram[0].get_start(), [-2, -1, 0], atol=1e-8)
        np.testing.assert_allclose(diagram[0].get_end(), [-1, 2, 0], atol=1e-8)

    def test_quantity_arrow_requires_one_typed_input(self) -> None:
        graph, timeline, config = net_force_fixture()
        graph.edges.pop(2)
        result = compile_graph(graph, timeline, config)
        self.assertTrue(any(issue.code == "physics.quantity_input" and issue.node_id == "arrow"
                            for issue in result.issues), result.issues)
