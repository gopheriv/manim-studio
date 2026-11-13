from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.compiler import compile_graph, compile_ir
from app.ir import AnimationSceneIR, migrate_editor_scene
from app.schemas import GraphRequest
from catalog_fixture_utils import execute_construct_without_render


def motion(actions: list[tuple[str, str, float, float, str]]) -> GraphRequest:
    return GraphRequest.model_validate({
        "graph": {
            "nodes": [{"id": obj, "componentId": "geometry.dot", "parameters": {"x": index * 5}}
                      for index, obj in enumerate(dict.fromkeys(action[4] for action in actions))] + [
                {"id": name, "componentId": f"animation.{kind}"} for name, kind, *_ in actions
            ],
            "edges": [{"id": f"wire-{name}", "source": obj, "target": name} for name, _, _, _, obj in actions],
        },
        "timeline": [{"id": f"event-{name}", "nodeId": name, "start": start, "duration": duration}
                     for name, _, start, duration, _ in actions],
    })


class TemporalCompilerTests(unittest.TestCase):
    def test_independent_partial_events_keep_distinct_starts_and_finish_at_their_own_end(self) -> None:
        from manim import Dot

        request = motion([("first", "shift", 0, 2, "left"), ("second", "shift", 1, 2, "right"),
                          ("third", "shift", 2, 1, "left")])
        result = compile_graph(request.graph, request.timeline, request.scene)
        self.assertTrue(result.valid, result.issues)
        observed = []

        def capture(scene):
            observed.append(sorted(obj.get_center()[0] for obj in scene.mobjects if isinstance(obj, Dot)))

        scene = execute_construct_without_render(result.code, sample=capture)
        capture(scene)
        self.assertAlmostEqual(observed[0][0], 0.375)
        self.assertAlmostEqual(observed[0][1], 5)
        self.assertAlmostEqual(observed[-1][0], 2)
        self.assertAlmostEqual(observed[-1][1], 6)

    def test_shared_position_writes_report_target_events_and_half_open_interval(self) -> None:
        request = motion([("first", "shift", 0, 2, "shape"), ("second", "move_to", 1, 3, "shape")])
        result = migrate_editor_scene(request.graph, request.timeline, request.scene, scene_id="demo")
        issue, = result.validation.issues
        self.assertEqual((issue.code, issue.scene_id, issue.node_id), ("timeline.resource_conflict", "demo", "second"))
        self.assertEqual((issue.event_id, issue.related_event_id), ("event-second", "event-first"))
        self.assertEqual((issue.target_id, issue.property, issue.start, issue.end), ("shape", "position", 1, 2))
        self.assertTrue(issue.resolution)

    def test_decimal_touching_boundaries_do_not_overlap(self) -> None:
        request = motion([("first", "shift", 0.1, 0.2, "shape"), ("second", "move_to", 0.3, 0.4, "shape")])
        result = compile_graph(request.graph, request.timeline, request.scene)
        self.assertTrue(result.valid, result.issues)
        self.assertNotIn("_SequenceStep", result.code)

    def test_source_map_matches_staggered_statements_and_identifies_events(self) -> None:
        request = motion([("first", "shift", 0, 2, "left"), ("second", "shift", 1, 2, "right")])
        result = compile_graph(request.graph, request.timeline, request.scene, project_id="project", scene_id="scene")
        self.assertTrue(result.valid, result.issues)
        lines = result.code.splitlines()
        by_node = {entry.node_id: entry for entry in result.source_map}
        self.assertIn("obj_left = Dot", lines[by_node["left"].start_line - 1])
        entry = by_node["second"]
        self.assertEqual((entry.project_id, entry.scene_id, entry.event_id), ("project", "scene", "event-second"))
        self.assertEqual((entry.operation, entry.parameters), ("shift", ("x", "y")))
        self.assertIn("obj_right.animate.shift", lines[entry.start_line - 1])
        canonical = migrate_editor_scene(request.graph, request.timeline, request.scene,
                                         project_id="project", scene_id="scene")
        self.assertEqual(result, compile_ir(canonical.ir))

    def test_camera_orientation_can_precede_a_move_at_the_same_start(self) -> None:
        request = GraphRequest.model_validate({
            "graph": {"nodes": [{"id": "orient", "componentId": "camera.set_orientation"},
                                {"id": "move", "componentId": "camera.move"}]},
            "timeline": [{"nodeId": "orient", "start": 0, "duration": 1},
                         {"nodeId": "move", "start": 0, "duration": 1}],
        })
        result = compile_graph(request.graph, request.timeline, request.scene)
        self.assertTrue(result.valid, result.issues)
        lines = result.code.splitlines()
        by_node = {entry.node_id: entry for entry in result.source_map}
        self.assertLess(by_node["orient"].start_line, by_node["move"].start_line)
        self.assertIn("self.set_camera_orientation", lines[by_node["orient"].start_line - 1])
        self.assertIn("self.move_camera", lines[by_node["move"].start_line - 1])

    def test_reintroducing_an_object_recovers_its_lifetime(self) -> None:
        actions = [("remove", "fade_out", 0, 1, "shape"), ("move", "shift", 2, 1, "shape")]
        request = motion(actions)
        result = compile_graph(request.graph, request.timeline, request.scene)
        self.assertEqual(result.issues[0].code, "timeline.object_unavailable")
        request = motion([*actions, ("return", "fade_in", 1, 1, "shape")])
        result = compile_graph(request.graph, request.timeline, request.scene)
        self.assertTrue(result.valid, result.issues)
        self.assertIn("self.add(obj_shape)", result.code)

    def test_prior_ir_exports_compile_and_supplied_resource_metadata_is_validated(self) -> None:
        request = motion([("move", "shift", 0, 2, "shape")])
        analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
        serialized = json.loads(analysis.ir.canonical_bytes())
        event, = serialized["events"]
        self.assertEqual(event["write_set"], [{"node_id": "shape", "property": "position"}])
        for field in ("operation", "end", "composition_policy", "read_set", "write_set"):
            del event[field]
        self.assertTrue(compile_ir(AnimationSceneIR.model_validate(serialized)).valid)
        event["write_set"] = []
        result = compile_ir(AnimationSceneIR.model_validate(serialized))
        self.assertEqual(result.issues[0].code, "ir.noncanonical")
