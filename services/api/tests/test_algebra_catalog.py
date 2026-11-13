from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_graph
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def projection_fixture(direction: list[float] | None = None) -> tuple[NodeGraph, list[TimelineEvent], SceneConfig]:
    graph = NodeGraph.model_validate({
        "nodes": [
            {"id": "u", "componentId": "algebra.vector_value", "parameters": {"coordinates": [3, 4]}},
            {"id": "v", "componentId": "algebra.vector_value", "parameters": {"coordinates": direction if direction is not None else [2, 0]}},
            {"id": "projection", "componentId": "algebra.project_vector"},
            {"id": "show", "componentId": "animation.fade_in"},
        ],
        "edges": [
            {"id": "input-u", "source": "u", "sourceHandle": "vector", "target": "projection", "targetHandle": "vector"},
            {"id": "input-v", "source": "v", "sourceHandle": "vector", "target": "projection", "targetHandle": "direction"},
            {"id": "reveal", "source": "projection", "target": "show"},
        ],
    })
    timeline = [TimelineEvent.model_validate({"nodeId": "show", "start": 0, "duration": 0.5})]
    return graph, timeline, SceneConfig()


class AlgebraCatalogTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_projection_uses_the_connected_vector_even_if_direction_is_not_unit_length(self) -> None:
        import numpy as np

        result = compile_graph(*projection_fixture())
        self.assertTrue(result.valid, result.issues)
        diagram, = execute_construct_without_render(result.code or "").mobjects
        np.testing.assert_allclose(diagram[2].get_end(), [3, 0, 0], atol=1e-8)
        np.testing.assert_allclose(diagram[3].get_start(), [3, 4, 0], atol=1e-8)
        np.testing.assert_allclose(diagram[3].get_end(), [3, 0, 0], atol=1e-8)

    def test_projection_reports_a_zero_direction_on_the_operation(self) -> None:
        result = compile_graph(*projection_fixture([0, 0]))
        self.assertFalse(result.valid)
        self.assertTrue(any(issue.node_id == "projection" and "nonzero" in issue.message.lower()
                            for issue in result.issues), result.issues)
