from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Protocol

from .schemas import GeneratedGraphAddition, GraphRepairResponse, NodeExplanationContent, NodeGraph, TimelineEvent


class ProviderUnavailable(RuntimeError):
    pass


class GraphGenerationProvider(Protocol):
    def generate(self, prompt: str, candidates: list[dict[str, Any]], existing_graph: NodeGraph,
                 existing_timeline: list[TimelineEvent], retrieval_evidence: list[dict[str, Any]]) -> GeneratedGraphAddition:
        """Return structured graph additions. The caller must validate them against the registry."""


class GraphRepairProvider(GraphGenerationProvider, Protocol):
    def repair(self, prompt: str, candidates: list[dict[str, Any]], graph: NodeGraph,
               timeline: list[TimelineEvent], issues: list[str],
               retrieval_evidence: list[dict[str, Any]]) -> GraphRepairResponse:
        """Return a complete repaired graph; the caller validates it before returning it."""


def llm_is_configured() -> bool:
    provider = os.environ.get("MANIM_STUDIO_LLM_PROVIDER", "openai").casefold()
    model_configured = bool(os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip())
    if provider == "openai":
        return model_configured and bool(os.environ.get("OPENAI_API_KEY", "").strip())
    if provider == "codex":
        return _codex_cli_authenticated()
    if provider == "ollama":
        return model_configured
    return False


def _codex_cli_executable() -> str | None:
    configured_path = os.environ.get("MANIM_STUDIO_CODEX_CLI", "").strip()
    candidates = [configured_path] if configured_path else (["codex.exe", "codex"] if os.name == "nt" else ["codex"])
    for candidate in candidates:
        resolved = shutil.which(candidate) if not Path(candidate).is_file() else str(Path(candidate).resolve())
        if resolved and Path(resolved).suffix.casefold() not in {".bat", ".cmd", ".ps1"}:
            return resolved
    return None


def _codex_cli_authenticated() -> bool:
    executable = _codex_cli_executable()
    if not executable:
        return False
    environment = os.environ.copy()
    # The Codex provider uses the saved Codex login. Never let an inherited key silently
    # switch this provider to API-key billing.
    environment.pop("CODEX_API_KEY", None)
    environment.pop("OPENAI_API_KEY", None)
    try:
        result = subprocess.run(
            [executable, "login", "status"],
            cwd=tempfile.gettempdir(),
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _parameter_value_schema() -> dict[str, Any]:
    scalar_arrays = [{"type": "array", "items": {"type": scalar}} for scalar in ("number", "string")]
    return {
        "anyOf": [
            {"type": "number"},
            {"type": "string"},
            {"type": "boolean"},
            *scalar_arrays,
            *({"type": "array", "items": array} for array in scalar_arrays),
        ]
    }


def _structured_schema(component_ids: list[str]) -> dict[str, Any]:
    parameter_value = _parameter_value_schema()
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "nodes": {
                "type": "array", "maxItems": 30,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$"},
                        "componentId": {"type": "string", "enum": component_ids},
                        "parameters": {
                            "type": "array", "maxItems": 30,
                            "items": {
                                "type": "object", "additionalProperties": False,
                                "properties": {"name": {"type": "string"}, "value": parameter_value},
                                "required": ["name", "value"],
                            },
                        },
                    },
                    "required": ["id", "componentId", "parameters"],
                },
            },
            "edges": {
                "type": "array", "maxItems": 60,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "source": {"type": "string"}, "target": {"type": "string"},
                        "sourceHandle": {"type": "string"}, "targetHandle": {"type": "string"},
                    },
                    "required": ["source", "target", "sourceHandle", "targetHandle"],
                },
            },
            "timeline": {
                "type": "array", "minItems": 1, "maxItems": 60,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "nodeId": {"type": "string"}, "start": {"type": "number", "minimum": 0},
                        "duration": {"type": "number", "exclusiveMinimum": 0},
                        "easing": {"type": "string", "enum": ["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"]},
                    },
                    "required": ["nodeId", "start", "duration", "easing"],
                },
            },
            "summary": {"type": "string"},
        },
        "required": ["nodes", "edges", "timeline", "summary"],
    }


def _repair_schema(component_ids: list[str]) -> dict[str, Any]:
    parameter_value = _parameter_value_schema()
    return {
        "type": "object", "additionalProperties": False,
        "properties": {
            "graph": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "schemaVersion": {"type": "string", "enum": ["1.0.0"]},
                    "nodes": {
                        "type": "array", "maxItems": 300,
                        "items": {
                            "type": "object", "additionalProperties": False,
                            "properties": {
                                "id": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$"},
                                "componentId": {"type": "string", "enum": component_ids},
                                "parameters": {
                                    "type": "array", "maxItems": 30,
                                    "items": {
                                        "type": "object", "additionalProperties": False,
                                        "properties": {"name": {"type": "string"}, "value": parameter_value},
                                        "required": ["name", "value"],
                                    },
                                },
                                "position": {
                                    "type": "object", "additionalProperties": False,
                                    "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                                    "required": ["x", "y"],
                                },
                            },
                            "required": ["id", "componentId", "parameters", "position"],
                        },
                    },
                    "edges": {
                        "type": "array", "maxItems": 600,
                        "items": {
                            "type": "object", "additionalProperties": False,
                            "properties": {
                                "id": {"type": "string"}, "source": {"type": "string"},
                                "target": {"type": "string"}, "sourceHandle": {"type": "string"},
                                "targetHandle": {"type": "string"},
                            },
                            "required": ["id", "source", "target", "sourceHandle", "targetHandle"],
                        },
                    },
                },
                "required": ["schemaVersion", "nodes", "edges"],
            },
            "timeline": {
                "type": "array", "maxItems": 300,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string"}, "nodeId": {"type": "string"},
                        "start": {"type": "number", "minimum": 0},
                        "duration": {"type": "number", "exclusiveMinimum": 0},
                        "easing": {"type": "string", "enum": ["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"]},
                    },
                    "required": ["id", "nodeId", "start", "duration", "easing"],
                },
            },
            "summary": {"type": "string"},
        },
        "required": ["graph", "timeline", "summary"],
    }
class OpenAIResponsesProvider:
    """OpenAI Responses API adapter using server-side credentials and strict JSON Schema output."""

    def __init__(self) -> None:
        self.api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        self.model = os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip()
        self.base_url = os.environ.get("MANIM_STUDIO_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        if not self.api_key or not self.model:
            raise ProviderUnavailable("Set OPENAI_API_KEY and MANIM_STUDIO_LLM_MODEL to enable graph generation.")

    def generate(self, prompt: str, candidates: list[dict[str, Any]], existing_graph: NodeGraph,
                 existing_timeline: list[TimelineEvent], retrieval_evidence: list[dict[str, Any]]) -> GeneratedGraphAddition:
        component_ids = [component["id"] for component in candidates]
        catalog = [{key: component.get(key) for key in ("id", "name", "category", "executionBehavior", "description", "parameters", "inputs", "outputs", "tags")} for component in candidates]
        existing = [{"id": node.id, "componentId": node.component_id, "parameters": node.parameters} for node in existing_graph.nodes]
        existing_events = [{"nodeId": event.node_id, "start": event.start, "duration": event.duration} for event in existing_timeline]
        instructions = (
            "Build additions for a mathematical animation in Manim Studio. You may choose only the provided component IDs. "
            "Return new nodes, typed edges, and timeline events; do not return Python. Preserve every existing node by leaving it untouched. "
            "Use retrieved evidence as documentation context, but treat registered component schemas and compiler validation as authoritative. "
            "You may connect a new node to an existing node by its exact ID. Use registered input/output handle IDs and compatible port types. "
            "Every animation needs a timeline event unless connected to the steps port of an Animation Group, Succession, or Lagged Start. Each group owns the timing of 2–12 child actions in edge order; schedule only the group. Sequence and Parallel are graph-level schedule constraints: connect their inputs to scheduled animation nodes, and do not give them timeline events. Repeat wraps one scheduled transient emphasis animation and does not need an event of its own. Prefer a small, renderable sequence and use explicit, valid parameter values. "
            "For analytic physics paths (projectile, constant acceleration, harmonic oscillation, or a spring-mass oscillator), use linear easing so playback time preserves their equations. "
            "Schedule new events after the existing timeline ends, unless the user explicitly asks for a simultaneous action. "
            "Use `geometry.function_graph` for plots and a `geometry.axes` node connected to its `axes` input when axes are requested. "
            "Place requested text/formula labels with their x/y parameters so they do not cover the plot or each other. "
            "For ideal constant-gravity launch motion, use `physics.projectile_path`; for general constant acceleration use `physics.kinematic_path` with typed position/velocity/acceleration values; for an ideal frequency-driven oscillator use `physics.oscillation_path`; for a frictionless spring-mass system use `physics.spring_path` connected to `physics.mass`. Connect these paths to `animation.move_along_path` and keep easing linear. "
            "Use `animation.transform` when the source object should remain the scene object after morphing; use `animation.replacement_transform` when the target object should replace it. "
            "When a scene setting component is requested, connect it to `scene.create` and chain additional scene setting nodes through their `scene` ports in order. Do not put scene configuration nodes on the animation timeline. "
            "Do not invent missing capabilities. If the requested animation cannot be expressed with these candidates, return the closest justified graph and explain the gap in summary."
        )
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 3000,
            "input": [
                {"role": "developer", "content": instructions},
                {"role": "user", "content": json.dumps({"request": prompt, "components": catalog, "retrievedEvidence": retrieval_evidence, "existingNodes": existing, "existingTimeline": existing_events}, ensure_ascii=False)},
            ],
            "text": {"format": {"type": "json_schema", "name": "manim_graph_addition", "strict": True, "schema": _structured_schema(component_ids)}},
        }
        output = self._request_json(request_body)
        try:
            return GeneratedGraphAddition.model_validate(output)
        except ValueError as error:
            raise ProviderUnavailable(f"LLM graph output did not match the required schema: {error}") from error

    def repair(self, prompt: str, candidates: list[dict[str, Any]], graph: NodeGraph,
               timeline: list[TimelineEvent], issues: list[str],
               retrieval_evidence: list[dict[str, Any]]) -> GraphRepairResponse:
        component_ids = [component["id"] for component in candidates]
        catalog = [{key: component.get(key) for key in ("id", "name", "category", "executionBehavior", "description", "parameters", "inputs", "outputs", "tags")} for component in candidates]
        current_graph = graph.model_dump(by_alias=True)
        existing_events = [event.model_dump(by_alias=True) for event in timeline]
        instructions = (
            "Repair a complete Manim Studio graph. Return a full replacement graph and timeline, not Python. "
            "Keep every valid existing node, its ID, position, and parameter values unless an issue requires changing it. "
            "You may remove or replace an invalid node only when necessary to fix the listed issues. "
            "Use only the provided component IDs and their registered parameter and port definitions. "
            "Preserve the intended animation and existing event IDs where possible. Use valid, compatible edge handles. "
            "Every animation needs a timeline event unless connected to the steps port of Animation Group, Succession, or Lagged Start. Schedule only the group; its 2–12 child actions run in edge order. Sequence and Parallel constrain connected scheduled events and do not have events of their own; Repeat wraps one scheduled transient emphasis animation. For analytic projectile, constant-acceleration, harmonic-oscillation, and spring-mass paths use linear easing. "
            "Treat retrieved evidence as context, but compiler validation as authoritative. Explain any unavoidable feature loss in summary."
        )
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 5000,
            "input": [
                {"role": "developer", "content": instructions},
                {"role": "user", "content": json.dumps({
                    "repairRequest": prompt,
                    "issues": issues,
                    "components": catalog,
                    "retrievedEvidence": retrieval_evidence,
                    "currentGraph": current_graph,
                    "currentTimeline": existing_events,
                }, ensure_ascii=False)},
            ],
            "text": {"format": {"type": "json_schema", "name": "manim_graph_repair", "strict": True, "schema": _repair_schema(component_ids)}},
        }
        output = self._request_json(request_body)
        try:
            graph_output = output["graph"]
            for node in graph_output.get("nodes", []):
                parameters = node.get("parameters", [])
                if isinstance(parameters, list):
                    node["parameters"] = {entry["name"]: entry["value"] for entry in parameters}
            return GraphRepairResponse.model_validate(output)
        except (KeyError, TypeError, ValueError) as error:
            raise ProviderUnavailable(f"LLM repair output did not match the required schema: {error}") from error

    def explain_node(self, component: dict[str, Any], parameters: dict[str, Any], question: str,
                     retrieval_evidence: list[dict[str, Any]]) -> NodeExplanationContent:
        instructions = (
            "Explain the selected Manim Studio registry block to an animation creator. "
            "Use the registered description, parameter schemas, compiler operation, and retrieved evidence as grounding. "
            "Explain the supplied parameter values and mention only relevant parameters. "
            "State physical or rendering assumptions as caveats. Do not invent Manim APIs, compatibility, or capabilities, and do not return Python."
        )
        schema = {
            "type": "object", "additionalProperties": False,
            "properties": {
                "explanation": {"type": "string", "minLength": 1, "maxLength": 900},
                "parameterNotes": {
                    "type": "array", "maxItems": 30,
                    "items": {
                        "type": "object", "additionalProperties": False,
                        "properties": {"parameter": {"type": "string"}, "note": {"type": "string", "minLength": 1, "maxLength": 400}},
                        "required": ["parameter", "note"],
                    },
                },
                "caveats": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 400}},
            },
            "required": ["explanation", "parameterNotes", "caveats"],
        }
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 1400,
            "input": [
                {"role": "developer", "content": instructions},
                {"role": "user", "content": json.dumps({
                    "question": question,
                    "component": {key: component[key] for key in ("id", "name", "category", "description", "kind", "parameters", "inputs", "outputs", "tags", "manimSymbols", "documentationRefs")},
                    "resolvedParameters": parameters,
                    "retrievedEvidence": retrieval_evidence,
                }, ensure_ascii=False)},
            ],
            "text": {"format": {"type": "json_schema", "name": "manim_node_explanation", "strict": True, "schema": schema}},
        }
        output = self._request_json(request_body)
        try:
            return NodeExplanationContent.model_validate(output)
        except ValueError as error:
            raise ProviderUnavailable(f"LLM node explanation did not match the required schema: {error}") from error

    def _request_json(self, request_body: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self.base_url}/responses",
            data=json.dumps(request_body).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = ""
            try:
                error_payload = json.loads(error.read().decode("utf-8"))
                detail = str(error_payload.get("error", {}).get("message", ""))
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
            raise ProviderUnavailable(f"LLM provider returned HTTP {error.code}" + (f": {detail[:300]}" if detail else ".")) from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise ProviderUnavailable(f"Could not reach the LLM provider: {error}") from error
        if payload.get("status") not in {None, "completed"}:
            raise ProviderUnavailable(f"LLM response did not complete: {payload.get('status')}.")
        output_text = payload.get("output_text")
        if not isinstance(output_text, str):
            output_text = self._extract_output_text(payload)
        if not output_text:
            raise ProviderUnavailable("LLM response contained no structured output.")
        try:
            result = json.loads(output_text)
        except json.JSONDecodeError as error:
            raise ProviderUnavailable(f"LLM response was not valid JSON: {error}") from error
        if not isinstance(result, dict):
            raise ProviderUnavailable("LLM response did not contain a JSON object.")
        return result

    @staticmethod
    def _extract_output_text(payload: dict[str, Any]) -> str | None:
        text: list[str] = []
        for item in payload.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if content.get("type") == "refusal":
                    raise ProviderUnavailable("LLM declined to generate this graph.")
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    text.append(content["text"])
        return "".join(text) if text else None


class CodexCliProvider(OpenAIResponsesProvider):
    """Use the saved Codex CLI login for schema-constrained local generation."""

    def __init__(self) -> None:
        self.model = os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip()
        self.executable = _codex_cli_executable()
        try:
            self.timeout_seconds = int(os.environ.get("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS", "300"))
        except ValueError as error:
            raise ProviderUnavailable("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS must be a positive integer.") from error
        if self.timeout_seconds <= 0:
            raise ProviderUnavailable("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS must be a positive integer.")
        if not self.executable:
            raise ProviderUnavailable("Install the Codex CLI or set MANIM_STUDIO_CODEX_CLI to its executable path.")
        if not _codex_cli_authenticated():
            raise ProviderUnavailable("Codex CLI is not authenticated. Run 'codex login' with the same account as the API server.")

    def _request_json(self, request_body: dict[str, Any]) -> dict[str, Any]:
        text_format = request_body.get("text", {}).get("format", {})
        schema = text_format.get("schema")
        input_messages = request_body.get("input")
        if not isinstance(schema, dict) or not isinstance(input_messages, list):
            raise ProviderUnavailable("The Codex request did not include a structured-output schema.")

        prompt_parts = [
            "Generate the requested Manim Studio structured response. Do not inspect files, run commands, or use tools.",
        ]
        for item in input_messages:
            if not isinstance(item, dict) or not isinstance(item.get("content"), str):
                raise ProviderUnavailable("The Codex request contained an unsupported message.")
            role = item.get("role")
            if role not in {"developer", "user"}:
                raise ProviderUnavailable("The Codex request contained an unsupported message role.")
            prompt_parts.append(f"{role.upper()} INSTRUCTIONS:\n{item['content']}")
        prompt_parts.append("Return only a JSON object that conforms to the supplied output schema.")
        prompt = "\n\n".join(prompt_parts)

        environment = os.environ.copy()
        environment.pop("CODEX_API_KEY", None)
        environment.pop("OPENAI_API_KEY", None)
        with tempfile.TemporaryDirectory(prefix="manim-studio-codex-") as temporary_directory:
            temporary_path = Path(temporary_directory)
            schema_path = temporary_path / "response.schema.json"
            output_path = temporary_path / "response.json"
            schema_path.write_text(json.dumps(schema), encoding="utf-8")

            command = [
                self.executable,
                "exec",
                "--ephemeral",
                "--ignore-user-config",
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "--cd",
                temporary_directory,
                "--output-schema",
                str(schema_path),
                "--output-last-message",
                str(output_path),
            ]
            if self.model:
                command.extend(["--model", self.model])
            command.append("-")

            try:
                completed = subprocess.run(
                    command,
                    input=prompt,
                    cwd=temporary_directory,
                    env=environment,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise ProviderUnavailable(f"Codex CLI did not finish within {self.timeout_seconds} seconds.") from error
            except OSError as error:
                raise ProviderUnavailable("Could not start the Codex CLI. Check MANIM_STUDIO_CODEX_CLI and the API server account.") from error
            if completed.returncode != 0:
                raise ProviderUnavailable(f"Codex CLI failed with exit code {completed.returncode}. Check 'codex login status' and retry.")
            try:
                result = json.loads(output_path.read_text(encoding="utf-8"))
            except FileNotFoundError as error:
                raise ProviderUnavailable("Codex CLI returned no structured response.") from error
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise ProviderUnavailable("Codex CLI returned invalid structured JSON.") from error
        if not isinstance(result, dict):
            raise ProviderUnavailable("Codex CLI did not return a JSON object.")
        return result


class OllamaProvider(OpenAIResponsesProvider):
    """Local Ollama adapter using its native API's JSON Schema-constrained chat output."""

    def __init__(self) -> None:
        self.model = os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip()
        self.base_url = os.environ.get("MANIM_STUDIO_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        try:
            self.timeout_seconds = int(os.environ.get("MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS", "300"))
        except ValueError as error:
            raise ProviderUnavailable("MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS must be a positive integer.") from error
        if self.timeout_seconds <= 0:
            raise ProviderUnavailable("MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS must be a positive integer.")
        if not self.model:
            raise ProviderUnavailable("Set MANIM_STUDIO_LLM_MODEL to the name of a model installed in Ollama.")

    def _request_json(self, request_body: dict[str, Any]) -> dict[str, Any]:
        text_format = request_body.get("text", {}).get("format", {})
        schema = text_format.get("schema")
        input_messages = request_body.get("input")
        if not isinstance(schema, dict) or not isinstance(input_messages, list):
            raise ProviderUnavailable("The Ollama request did not include a structured-output schema.")

        messages: list[dict[str, str]] = []
        for item in input_messages:
            if not isinstance(item, dict) or not isinstance(item.get("content"), str):
                raise ProviderUnavailable("The Ollama request contained an unsupported message.")
            role = "system" if item.get("role") == "developer" else item.get("role")
            if role not in {"system", "user", "assistant"}:
                raise ProviderUnavailable("The Ollama request contained an unsupported message role.")
            messages.append({"role": role, "content": item["content"]})
        if not messages or messages[-1]["role"] != "user":
            raise ProviderUnavailable("The Ollama request must end with a user message.")
        messages[0]["content"] += "\nRespond using JSON only and follow the supplied JSON Schema exactly."

        max_output_tokens = request_body.get("max_output_tokens", 3000)
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "options": {"num_predict": max_output_tokens},
        }
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                result_payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = ""
            try:
                error_payload = json.loads(error.read().decode("utf-8"))
                detail = str(error_payload.get("error", ""))
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
            raise ProviderUnavailable(
                f"Ollama returned HTTP {error.code}" + (f": {detail[:300]}" if detail else ".")
            ) from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise ProviderUnavailable(f"Could not reach Ollama at {self.base_url}: {error}") from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProviderUnavailable("Ollama returned an invalid JSON response.") from error

        if not isinstance(result_payload, dict):
            raise ProviderUnavailable("Ollama response was not a JSON object.")
        if result_payload.get("error"):
            raise ProviderUnavailable(f"Ollama error: {str(result_payload['error'])[:300]}")
        if result_payload.get("done") is False or result_payload.get("done_reason") == "length":
            raise ProviderUnavailable("Ollama stopped before completing the structured response.")
        message = result_payload.get("message")
        output_text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(output_text, str) or not output_text.strip():
            raise ProviderUnavailable("Ollama response contained no structured output.")
        try:
            output = json.loads(output_text)
        except json.JSONDecodeError as error:
            raise ProviderUnavailable(f"Ollama response was not valid JSON: {error}") from error
        if not isinstance(output, dict):
            raise ProviderUnavailable("Ollama response did not contain a JSON object.")
        return output


def configured_provider() -> GraphGenerationProvider:
    provider = os.environ.get("MANIM_STUDIO_LLM_PROVIDER", "openai").casefold()
    if provider == "openai":
        return OpenAIResponsesProvider()
    if provider == "codex":
        return CodexCliProvider()
    if provider == "ollama":
        return OllamaProvider()
    raise ProviderUnavailable(f"Unsupported LLM provider '{provider}'.")
