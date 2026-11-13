from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render

from app.compiler import compile_graph
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def grouped_fixture(kind: str, direct_child_event: bool = False):
    nodes = [{"id": "first_shape", "componentId": "geometry.circle"},
             {"id": "second_shape", "componentId": "geometry.square"},
             {"id": "z_first", "componentId": "animation.create"},
             {"id": "a_second", "componentId": "animation.create"},
             {"id": "group", "componentId": f"animation.{kind}"}]
    edges = [{"id": "first-shape", "source": "first_shape", "target": "z_first"},
             {"id": "second-shape", "source": "second_shape", "target": "a_second"},
             {"id": "first-step", "source": "z_first", "target": "group", "sourceHandle": "animation", "targetHandle": "steps"},
             {"id": "second-step", "source": "a_second", "target": "group", "sourceHandle": "animation", "targetHandle": "steps"}]
    timeline = [TimelineEvent.model_validate({"nodeId": "group", "start": 0, "duration": 2})]
    if direct_child_event:
        timeline.append(TimelineEvent.model_validate({"nodeId": "z_first", "start": 2, "duration": 1}))
    return NodeGraph.model_validate({"nodes": nodes, "edges": edges}), timeline, SceneConfig()


class AnimationCatalogTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_succession_uses_wire_order_and_one_timeline_event(self) -> None:
        result = compile_graph(*grouped_fixture("succession"))
        self.assertTrue(result.valid, result.issues)
        snapshots = []
        scene = execute_construct_without_render(result.code or "", sample=lambda scene: snapshots.append(
            tuple(type(obj).__name__ for obj in scene.mobjects if type(obj).__name__ in {"Circle", "Square"})))
        self.assertEqual(snapshots[0], ("Circle",))
        self.assertTrue({"Circle", "Square"}.issubset(type(obj).__name__ for obj in scene.mobjects))

    def test_grouped_child_cannot_also_run_standalone(self) -> None:
        result = compile_graph(*grouped_fixture("succession", direct_child_event=True))
        self.assertTrue(any(issue.code == "timeline.grouped_child" and issue.node_id == "z_first"
                            for issue in result.issues), result.issues)

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_succession_builds_a_relative_move_from_the_previous_result(self) -> None:
        import numpy as np
        from manim import Dot

        graph = NodeGraph.model_validate({
            "nodes": [{"id": "dot", "componentId": "geometry.dot"},
                      {"id": "first", "componentId": "animation.shift", "parameters": {"x": 2}},
                      {"id": "second", "componentId": "animation.shift", "parameters": {"x": 3}},
                      {"id": "group", "componentId": "animation.succession"}],
            "edges": [{"id": "dot-first", "source": "dot", "target": "first"},
                      {"id": "dot-second", "source": "dot", "target": "second"},
                      {"id": "first-step", "source": "first", "target": "group", "sourceHandle": "animation", "targetHandle": "steps"},
                      {"id": "second-step", "source": "second", "target": "group", "sourceHandle": "animation", "targetHandle": "steps"}],
        })
        timeline = [TimelineEvent.model_validate({"nodeId": "group", "start": 0, "duration": 2})]
        result = compile_graph(graph, timeline, SceneConfig())
        self.assertTrue(result.valid, result.issues)
        scene = execute_construct_without_render(result.code or "")
        dot = next(mob for mob in scene.mobjects if isinstance(mob, Dot))
        np.testing.assert_allclose(dot.get_center(), [5, 0, 0], atol=1e-8)
