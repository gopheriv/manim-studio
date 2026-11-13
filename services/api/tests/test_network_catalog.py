from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_graph
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def traversal_fixture(start: int = 1) -> tuple[NodeGraph, list[TimelineEvent], SceneConfig]:
    graph = NodeGraph.model_validate({
        "nodes": [
            {"id": "network", "componentId": "network.graph", "parameters": {
                "vertex_count": 5, "edges": [[1, 3], [1, 2], [2, 5], [3, 4]],
            }},
            {"id": "traversal", "componentId": "network.breadth_first", "parameters": {"start_vertex": start}},
            {"id": "show_network", "componentId": "animation.create"},
            {"id": "show_order", "componentId": "animation.fade_in"},
        ],
        "edges": [
            {"id": "connect", "source": "network", "target": "traversal", "targetHandle": "graph"},
            {"id": "show", "source": "network", "target": "show_network"},
            {"id": "reveal", "source": "traversal", "target": "show_order"},
        ],
    })
    timeline = [TimelineEvent.model_validate({"nodeId": node, "start": start, "duration": 0.5})
                for node, start in (("show_network", 0), ("show_order", 0.5))]
    return graph, timeline, SceneConfig()


class NetworkCatalogTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_breadth_first_labels_the_real_vertices_in_layer_order(self) -> None:
        result = compile_graph(*traversal_fixture())
        self.assertTrue(result.valid, result.issues)
        graph, order = execute_construct_without_render(result.code or "").mobjects
        self.assertEqual([label.text for label in order], ["1", "2", "3", "4", "5"])
        for label, vertex in zip(order, (1, 2, 3, 5, 4), strict=True):
            x, y = graph.vertices[vertex].get_center()[:2]
            lx, ly = label.get_center()[:2]
            self.assertAlmostEqual(x, lx)
            self.assertGreater(ly, y)

    def test_traversal_validates_its_start_against_connected_graph(self) -> None:
        result = compile_graph(*traversal_fixture(start=8))
        self.assertFalse(result.valid)
        self.assertTrue(any(issue.node_id == "traversal" and "vertex 8" in issue.message.lower()
                            for issue in result.issues), result.issues)

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_directed_traversal_respects_arrow_orientation(self) -> None:
        fixture, timeline, config = traversal_fixture(start=2)
        fixture.nodes[0].component_id = "network.directed_edges"
        result = compile_graph(fixture, timeline, config)
        self.assertTrue(result.valid, result.issues)
        graph, order = execute_construct_without_render(result.code or "").mobjects
        self.assertEqual([label.text for label in order], ["1", "2"])
        self.assertAlmostEqual(order[1].get_center()[0], graph.vertices[5].get_center()[0])

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_minimum_spanning_tree_uses_edge_weights_instead_of_hop_count(self) -> None:
        import numpy as np

        fixture, timeline, config = traversal_fixture()
        fixture.nodes[0].parameters.update(vertex_count=4, edges=[[1, 2], [1, 3], [2, 3], [2, 4], [3, 4]],
                                           weights=[10, 1, 2, 5, 3])
        fixture.nodes[1].component_id = "network.minimum_spanning_tree"
        fixture.nodes[1].parameters.clear()
        result = compile_graph(fixture, timeline, config)
        self.assertTrue(result.valid, result.issues)
        graph, highlights = execute_construct_without_render(result.code or "").mobjects
        self.assertEqual(len(highlights), 3)
        for highlight, edge in zip(highlights, [(1, 3), (2, 3), (3, 4)], strict=True):
            self.assertTrue(np.allclose(highlight.get_start(), graph.edges[edge].get_start()))
            self.assertTrue(np.allclose(highlight.get_end(), graph.edges[edge].get_end()))
