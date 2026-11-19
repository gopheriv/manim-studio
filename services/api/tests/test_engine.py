from __future__ import annotations

import unittest
from pathlib import Path

from app.engine import AnimationEngine, ManimCEEngine, get_engine
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


class AnimationEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine: AnimationEngine = get_engine()
        self.graph = NodeGraph.model_validate({
            "nodes": [
                {"id": "circle", "componentId": "geometry.circle"},
                {"id": "create", "componentId": "animation.create"},
            ],
            "edges": [{"id": "circle-create", "source": "circle", "target": "create"}],
        })
        self.timeline = [TimelineEvent.model_validate({"nodeId": "create", "start": 0, "duration": 1})]

    def test_manim_ce_adapter_validates_and_compiles_registered_graph(self) -> None:
        self.assertIsInstance(self.engine, ManimCEEngine)
        self.assertTrue(self.engine.validate(self.graph, self.timeline).valid)
        compiled = self.engine.compile(self.graph, self.timeline, SceneConfig())
        self.assertTrue(compiled.valid, compiled.issues)
        self.assertIn("Circle(", compiled.code)
        self.assertIn("Create(obj_circle", compiled.code)

    def test_render_command_maps_supported_quality_to_manimce(self) -> None:
        command = self.engine.render_command(Path("scene.py"), Path("media"), "preview")
        self.assertIn("-m", command)
        self.assertIn("manim", command)
        self.assertIn("-ql", command)
        # No PyPI version check on every render (it cost about 40 s per render on a slow connection).
        self.assertIn("--silent", command)
        self.assertEqual(command[command.index("--renderer") + 1], "cairo")
        self.assertEqual(command[-1], "GeneratedScene")

        production = self.engine.render_command(Path("scene.py"), Path("media"), "production")
        self.assertIn("-qh", production)

    def test_render_command_rejects_unknown_quality_and_engine_ids(self) -> None:
        with self.assertRaises(ValueError):
            self.engine.render_command(Path("scene.py"), Path("media"), "ultra")
        with self.assertRaises(ValueError):
            get_engine("manim_gl")


if __name__ == "__main__":
    unittest.main()
