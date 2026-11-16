from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ai import (
    CodexCliProvider,
    OllamaProvider,
    OpenAIResponsesProvider,
    ProviderUnavailable,
    _readable_provider_detail,
    configured_provider,
    llm_is_configured,
)
from app.registry import COMPONENT_BY_ID
from app.schemas import NodeGraph, ValidationIssue


class OpenAIResponsesProviderTests(unittest.TestCase):
    def test_node_explanation_uses_strict_schema_and_retrieved_evidence(self) -> None:
        output = {
            "explanation": "A circle is created with the selected radius.",
            "parameterNotes": [{"parameter": "radius", "note": "Measured in scene units."}],
            "caveats": [],
        }

        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return json.dumps({"status": "completed", "output_text": json.dumps(output)}).encode("utf-8")

        captured = {}
        evidence = [{"recordId": "manim-api:0.21.0:geometry.circle:Circle:0", "excerpt": "Circle inherits from Arc."}]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "explain-test-key", "MANIM_STUDIO_LLM_MODEL": "test-model"}):
            provider = OpenAIResponsesProvider()
            with patch("app.ai.urllib.request.urlopen", side_effect=lambda request, timeout: (captured.update(request=request) or FakeResponse())):
                result = provider.explain_node(
                    COMPONENT_BY_ID["geometry.circle"], {"radius": 2}, "Explain radius.", evidence,
                )

        body = json.loads(captured["request"].data.decode("utf-8"))
        self.assertTrue(body["text"]["format"]["strict"])
        self.assertEqual(body["text"]["format"]["name"], "manim_node_explanation")
        self.assertEqual(json.loads(body["input"][1]["content"])["retrievedEvidence"], evidence)
        self.assertEqual(result.parameter_notes[0].parameter, "radius")

    def test_sends_server_side_key_and_strict_retrieved_id_schema(self) -> None:
        output = {
            "nodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": []}],
            "edges": [],
            "timeline": [{"nodeId": "create", "start": 0, "duration": 1}],
            "summary": "Create a circle.",
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"status": "completed", "output_text": json.dumps(output)}).encode("utf-8")

        captured = {}

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        retrieval_evidence = [{"recordId": "manimce-axes", "sourceUrl": "https://docs.manim.community/reference", "excerpt": "Axes can plot functions."}]
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "server-only-test-key",
            "MANIM_STUDIO_LLM_MODEL": "configured-model",
            "MANIM_STUDIO_OPENAI_BASE_URL": "https://api.example.test/v1",
        }), patch("app.ai.urllib.request.urlopen", side_effect=fake_urlopen):
            provider = OpenAIResponsesProvider()
            result = provider.generate("Draw a circle", [COMPONENT_BY_ID["geometry.circle"]], NodeGraph(), [], retrieval_evidence)

        request = captured["request"]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, "https://api.example.test/v1/responses")
        self.assertEqual(request.get_header("Authorization"), "Bearer server-only-test-key")
        self.assertEqual(captured["timeout"], 300.0)  # MANIM_STUDIO_OPENAI_TIMEOUT_SECONDS default
        self.assertEqual(body["reasoning"], {"effort": "high"})
        self.assertFalse(body["store"])
        self.assertEqual(json.loads(body["input"][1]["content"])["retrievedEvidence"], retrieval_evidence)
        self.assertEqual(body["text"]["format"]["type"], "json_schema")
        self.assertTrue(body["text"]["format"]["strict"])
        self.assertEqual(body["text"]["format"]["schema"]["properties"]["nodes"]["items"]["properties"]["componentId"]["enum"], ["geometry.circle"])
        self.assertEqual(result.summary, "Create a circle.")

    def test_repair_returns_bounded_schema_constrained_edits(self) -> None:
        output = {
            "nodes": [{"nodeId": "circle", "componentId": None, "parameters": [{"name": "radius", "value": 1.5}], "removeParameters": []}],
            "addNodes": [], "connections": [], "disconnect": [], "events": [], "removeEvents": [],
            "summary": "Fixed the radius.",
        }

        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return json.dumps({"status": "completed", "output_text": json.dumps(output)}).encode("utf-8")

        captured = {}
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "MANIM_STUDIO_LLM_MODEL": "test-model"}):
            provider = OpenAIResponsesProvider()
            with patch("app.ai.urllib.request.urlopen", side_effect=lambda request, timeout: (captured.update(request=request) or FakeResponse())):
                repaired = provider.repair(
                    "Fix the radius", [COMPONENT_BY_ID["geometry.circle"]],
                    NodeGraph(), [], [ValidationIssue(code="parameter.invalid", message="Invalid radius.", nodeId="circle")],
                    [], {"parameters": {"circle": ["radius"]}},
                )

        request_body = json.loads(captured["request"].data.decode("utf-8"))
        self.assertEqual(request_body["text"]["format"]["name"], "manim_repair_edits")
        self.assertTrue(request_body["text"]["format"]["strict"])
        schema = request_body["text"]["format"]["schema"]
        self.assertNotIn("graph", schema["properties"])
        self.assertEqual(schema["properties"]["nodes"]["maxItems"], 12)
        self.assertEqual(json.loads(request_body["input"][1]["content"])["editableScope"], {"parameters": {"circle": ["radius"]}})
        self.assertEqual(repaired.nodes[0].parameters[0].value, 1.5)
        self.assertEqual(repaired.summary, "Fixed the radius.")


class CodexCliProviderTests(unittest.TestCase):
    def test_codex_cli_uses_saved_login_and_schema_for_generation_repair_and_explanation(self) -> None:
        outputs = [
            {
                "nodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": []}],
                "edges": [],
                "timeline": [{"nodeId": "draw", "start": 0, "duration": 1, "easing": "linear"}],
                "summary": "Create a circle.",
            },
            {
                "nodes": [{"nodeId": "circle", "componentId": None, "parameters": [{"name": "radius", "value": 1.5}], "removeParameters": []}],
                "addNodes": [], "connections": [], "disconnect": [], "events": [], "removeEvents": [],
                "summary": "Fixed the radius.",
            },
            {"explanation": "Creates a circle.", "parameterNotes": [], "caveats": []},
        ]
        captured: list[tuple[list[str], dict[str, object]]] = []

        def fake_run(command, **kwargs):
            captured.append((command, kwargs))
            output_path = Path(command[command.index("--output-last-message") + 1])
            schema_path = Path(command[command.index("--output-schema") + 1])
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            self.assertEqual(schema["type"], "object")
            self.assertEqual(command[1], "exec")
            self.assertIn("--ephemeral", command)
            self.assertIn("--ignore-user-config", command)
            self.assertIn("--skip-git-repo-check", command)
            self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
            self.assertEqual(command[command.index("--model") + 1], "test-model")
            self.assertEqual(command[-1], "-")
            self.assertIn("DEVELOPER INSTRUCTIONS", kwargs["input"])
            self.assertNotEqual(Path(kwargs["cwd"]).resolve(), Path.cwd().resolve())
            self.assertNotIn("CODEX_API_KEY", kwargs["env"])
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            output_path.write_text(json.dumps(outputs[len(captured) - 1]), encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with patch.dict(os.environ, {
            "MANIM_STUDIO_LLM_PROVIDER": "codex",
            "MANIM_STUDIO_LLM_MODEL": "test-model",
            "MANIM_STUDIO_CODEX_TIMEOUT_SECONDS": "75",
            "CODEX_API_KEY": "must-not-be-forwarded",
            "OPENAI_API_KEY": "must-not-be-forwarded",
        }), patch("app.ai._codex_cli_executable", return_value="codex.exe"), \
             patch("app.ai._codex_cli_authenticated", return_value=True), \
             patch("app.ai.subprocess.run", side_effect=fake_run):
            self.assertTrue(llm_is_configured())
            provider = configured_provider()
            generated = provider.generate(
                "Draw a circle", [COMPONENT_BY_ID["geometry.circle"]], NodeGraph(), [],
                [{"recordId": "manim-api-circle", "excerpt": "Circle is a Manim mobject."}],
            )
            repaired = provider.repair(
                "Fix the radius", [COMPONENT_BY_ID["geometry.circle"]], NodeGraph(), [], [], [], {},
            )
            explained = provider.explain_node(
                COMPONENT_BY_ID["geometry.circle"], {"radius": 1}, "Explain this block.", [],
            )

        self.assertIsInstance(provider, CodexCliProvider)
        self.assertEqual(generated.summary, "Create a circle.")
        self.assertEqual(repaired.summary, "Fixed the radius.")
        self.assertEqual(explained.explanation, "Creates a circle.")
        self.assertEqual(len(captured), 3)
        self.assertEqual([kwargs["timeout"] for _, kwargs in captured], [75, 75, 75])

    def test_codex_provider_is_not_reported_configured_without_cli_authentication(self) -> None:
        with patch.dict(os.environ, {"MANIM_STUDIO_LLM_PROVIDER": "codex"}, clear=True), \
             patch("app.ai._codex_cli_executable", return_value="codex.exe"), \
             patch("app.ai._codex_cli_authenticated", return_value=False):
            self.assertFalse(llm_is_configured())
            with self.assertRaisesRegex(ProviderUnavailable, "Codex CLI is not authenticated"):
                configured_provider()


class OllamaProviderTests(unittest.TestCase):
    def test_local_provider_is_configured_without_openai_credentials(self) -> None:
        with patch.dict(os.environ, {
            "MANIM_STUDIO_LLM_PROVIDER": "ollama",
            "MANIM_STUDIO_LLM_MODEL": "llama3.1",
        }, clear=True):
            self.assertTrue(llm_is_configured())
            self.assertIsInstance(configured_provider(), OllamaProvider)

    def test_generate_repair_and_explain_use_local_schema_constrained_endpoint(self) -> None:
        outputs = [
            {
                "nodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": []}],
                "edges": [],
                "timeline": [{"nodeId": "draw", "start": 0, "duration": 1, "easing": "linear"}],
                "summary": "Create a circle.",
            },
            {
                "nodes": [{"nodeId": "circle", "componentId": None, "parameters": [{"name": "radius", "value": 1.5}], "removeParameters": []}],
                "addNodes": [], "connections": [], "disconnect": [], "events": [], "removeEvents": [],
                "summary": "Fixed the radius.",
            },
            {"explanation": "Creates a circle.", "parameterNotes": [], "caveats": []},
        ]
        captured: list[tuple[object, int]] = []

        class FakeResponse:
            def __init__(self, output: dict[str, object]) -> None:
                self.payload = json.dumps({"message": {"content": json.dumps(output)}, "done": True}).encode("utf-8")

            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return self.payload

        def fake_urlopen(request, timeout):
            captured.append((request, timeout))
            return FakeResponse(outputs[len(captured) - 1])

        with patch.dict(os.environ, {
            "MANIM_STUDIO_LLM_PROVIDER": "ollama",
            "MANIM_STUDIO_LLM_MODEL": "llama3.1",
            "MANIM_STUDIO_OLLAMA_URL": "http://127.0.0.1:11434",
        }, clear=True), patch("app.ai.urllib.request.urlopen", side_effect=fake_urlopen):
            provider = configured_provider()
            generated = provider.generate("Draw a circle", [COMPONENT_BY_ID["geometry.circle"]], NodeGraph(), [], [])
            repaired = provider.repair("Fix the radius", [COMPONENT_BY_ID["geometry.circle"]], NodeGraph(), [], [], [], {})
            explained = provider.explain_node(COMPONENT_BY_ID["geometry.circle"], {"radius": 1}, "Explain it", [])

        self.assertEqual(generated.summary, "Create a circle.")
        self.assertEqual(repaired.summary, "Fixed the radius.")
        self.assertEqual(explained.explanation, "Creates a circle.")
        self.assertEqual(len(captured), 3)
        for request, timeout in captured:
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(body["model"], "llama3.1")
            self.assertFalse(body["stream"])
            self.assertIn("properties", body["format"])
            self.assertEqual(body["messages"][0]["role"], "system")
            self.assertIn("JSON only", body["messages"][0]["content"])
            self.assertGreater(timeout, 60)


class ProviderErrorDetailTests(unittest.TestCase):
    def test_provider_detail_strips_terminal_escapes_and_truncates(self) -> None:
        raw = "Expected values to be strictly equal:\n\n\x1b[32mactual\x1b[39m \x1b[31mexpected\x1b[39m " + "x" * 400
        detail = _readable_provider_detail(raw)
        self.assertNotIn("\x1b", detail)
        self.assertNotIn("\n", detail)
        self.assertTrue(detail.startswith("Expected values to be strictly equal: actual expected"))
        self.assertLessEqual(len(detail), 200)
        self.assertTrue(detail.endswith("…"))


if __name__ == "__main__":
    unittest.main()



class CodexExecutableDiscoveryTests(unittest.TestCase):
    def test_npm_wrapper_resolves_to_the_vendored_native_binary(self) -> None:
        from app.ai import _npm_native_codex

        with tempfile.TemporaryDirectory() as root:
            prefix = Path(root)
            wrapper = prefix / "codex.cmd"
            wrapper.write_text("@echo off", encoding="utf-8")
            self.assertIsNone(_npm_native_codex(wrapper))
            native = prefix / "node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
            native.parent.mkdir(parents=True)
            native.write_bytes(b"MZ")
            self.assertEqual(_npm_native_codex(wrapper), str(native.resolve()))
