from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from app.bundled_examples import examples_directory
from app.compiler import compile_graph, compile_ir
from app.ir import AnimationSceneIR, migrate_editor_scene, to_editor_scene
from app.schemas import GraphRequest, ProjectDocument


def circle_request() -> GraphRequest:
    return GraphRequest.model_validate({
        "graph": {
            "nodes": [{"id": "circle", "componentId": "geometry.circle"},
                      {"id": "draw", "componentId": "animation.create"}],
            "edges": [{"id": "circle-draw", "source": "circle", "target": "draw"}],
        },
        "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
    })


class CanonicalIRTests(unittest.TestCase):
    def test_every_bundled_scene_round_trips_to_its_original_manim_source(self) -> None:
        root = examples_directory()
        self.assertIsNotNone(root)
        hashes = json.loads((Path(__file__).parent / "fixtures" / "ir_v1_source_hashes.json").read_text(encoding="utf-8"))
        self.assertEqual(set(hashes), {path.name for path in root.glob("*.json")})
        for name, original_hash in hashes.items():
            with self.subTest(example=name):
                project = ProjectDocument.model_validate_json((root / name).read_text(encoding="utf-8"))
                analysis = migrate_editor_scene(project.graph, project.timeline, project.scene, project_id=project.id)
                self.assertIsNotNone(analysis.ir, analysis.validation.issues)
                serialized = analysis.ir.canonical_bytes()
                restored = AnimationSceneIR.model_validate_json(serialized)
                self.assertEqual(restored.canonical_bytes(), serialized)
                compiled = compile_ir(restored)
                self.assertTrue(compiled.valid, compiled.issues)
                self.assertEqual(hashlib.sha256(compiled.code.encode("utf-8")).hexdigest(), original_hash)
                editor = to_editor_scene(restored)
                self.assertEqual(compile_graph(editor.graph, editor.timeline, editor.scene).code, compiled.code)

    def test_hash_ignores_node_order_and_canvas_position_and_stabilizes_missing_event_id(self) -> None:
        first, second = circle_request(), circle_request()
        second.graph.nodes.reverse()
        second.graph.nodes[1].position.x = 150
        a = migrate_editor_scene(first.graph, first.timeline, first.scene).ir
        b = migrate_editor_scene(second.graph, second.timeline, second.scene).ir
        self.assertEqual(a.digest(), b.digest())
        self.assertEqual(a.events[0].id, "event:draw")
        second.graph.nodes[1].parameters["radius"] = 2.4
        changed = migrate_editor_scene(second.graph, second.timeline, second.scene).ir
        self.assertNotEqual(a.digest(), changed.digest())

    def test_import_rejects_forged_port_metadata_and_unregistered_operations(self) -> None:
        request = circle_request()
        original = migrate_editor_scene(request.graph, request.timeline, request.scene).ir
        modified = json.loads(original.canonical_bytes())
        modified["connections"][0]["source"]["type"] = "tracker"
        result = compile_ir(AnimationSceneIR.model_validate(modified))
        self.assertFalse(result.valid)
        self.assertEqual(result.issues[0].code, "ir.noncanonical")
        modified["nodes"][0]["component_id"] = "python.exec"
        result = compile_ir(AnimationSceneIR.model_validate(modified))
        self.assertFalse(result.valid)
        self.assertEqual(result.issues[0].code, "component.unknown")

    def test_angle_and_range_validation_stops_after_malformed_inputs(self) -> None:
        request = GraphRequest.model_validate({"graph": {"nodes": [
            {"id": "star", "componentId": "geometry.star", "parameters": {"inner_radius": "bad"}},
            {"id": "axes", "componentId": "geometry.axes", "parameters": {"y_min": 10**350}},
        ]}})
        result = compile_graph(request.graph, request.timeline, request.scene)
        self.assertFalse(result.valid)
        self.assertEqual({issue.node_id for issue in result.issues if issue.code == "parameter.invalid"}, {"star", "axes"})

    def test_finds_examples_in_flattened_container_layout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "app"
            examples = app / "examples"
            examples.mkdir(parents=True)
            self.assertEqual(examples_directory(app / "app" / "main.py"), examples)
