"""Structured JSON Schema definitions, provider exceptions, protocol, and response helpers."""
from __future__ import annotations

import re
from typing import Any, Protocol

from ..schemas import (
    MAX_REPAIR_EDITS,
    GeneratedGraphAddition,
    NodeGraph,
    RepairEdits,
    TimelineEvent,
    ValidationIssue,
)

_TERMINAL_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_MAX_PROVIDER_RESPONSE_BYTES = 16 * 1024 * 1024


class ProviderUnavailable(RuntimeError):
    pass


class ProviderHTTPError(ProviderUnavailable):
    def __init__(self, message: str, status: int, detail: str) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


class GraphGenerationProvider(Protocol):
    def generate(
        self,
        prompt: str,
        candidates: list[dict[str, Any]],
        existing_graph: NodeGraph,
        existing_timeline: list[TimelineEvent],
        retrieval_evidence: list[dict[str, Any]],
    ) -> GeneratedGraphAddition:
        """Return structured graph additions. The caller must validate them against the registry."""

    def repair(
        self,
        prompt: str,
        candidates: list[dict[str, Any]],
        graph: NodeGraph,
        timeline: list[TimelineEvent],
        issues: list[ValidationIssue],
        retrieval_evidence: list[dict[str, Any]],
        editable_scope: dict[str, Any],
    ) -> RepairEdits:
        """Return a small edit list for the diagnosed part of a scene."""


def _read_bounded_response(stream: Any, limit: int = _MAX_PROVIDER_RESPONSE_BYTES) -> bytes:
    try:
        raw = stream.read(limit + 1)
    except TypeError:
        raw = stream.read()
    if len(raw) > limit:
        raise ProviderUnavailable(f"LLM provider response exceeded {limit} bytes.")
    return raw


def _readable_provider_detail(detail: str, limit: int = 200) -> str:
    """Strip terminal escapes and control characters so provider errors read cleanly in the UI."""
    text = " ".join(_TERMINAL_ESCAPE.sub("", detail).split())
    text = "".join(character for character in text if character.isprintable())
    return text if len(text) <= limit else f"{text[:limit - 1].rstrip()}…"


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
                "type": "array",
                "maxItems": 30,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$"},
                        "componentId": {"type": "string", "enum": component_ids},
                        "parameters": {
                            "type": "array",
                            "maxItems": 30,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {"name": {"type": "string"}, "value": parameter_value},
                                "required": ["name", "value"],
                            },
                        },
                    },
                    "required": ["id", "componentId", "parameters"],
                },
            },
            "edges": {
                "type": "array",
                "maxItems": 60,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "source": {"type": "string"},
                        "target": {"type": "string"},
                        "sourceHandle": {"type": "string"},
                        "targetHandle": {"type": "string"},
                    },
                    "required": ["source", "target", "sourceHandle", "targetHandle"],
                },
            },
            "timeline": {
                "type": "array",
                "minItems": 1,
                "maxItems": 60,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "nodeId": {"type": "string"},
                        "start": {"type": "number", "minimum": 0},
                        "duration": {"type": "number", "exclusiveMinimum": 0},
                        "easing": {
                            "type": "string",
                            "enum": ["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"],
                        },
                    },
                    "required": ["nodeId", "start", "duration", "easing"],
                },
            },
            "summary": {"type": "string", "maxLength": 500},
        },
        "required": ["nodes", "edges", "timeline", "summary"],
    }


def _repair_schema(component_ids: list[str]) -> dict[str, Any]:
    def record(**properties: Any) -> dict[str, Any]:
        return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(properties)}

    def edits(items: dict[str, Any]) -> dict[str, Any]:
        return {"type": "array", "maxItems": MAX_REPAIR_EDITS, "items": items}

    additions = _structured_schema(component_ids)["properties"]
    node = additions["nodes"]["items"]
    nullable_id = {"type": ["string", "null"]}
    replacement = {"anyOf": [{"type": "string", "enum": component_ids}, {"type": "null"}]} if component_ids else {"type": "null"}
    new_nodes = edits(node) if component_ids else {"type": "array", "maxItems": 0, "items": {"type": "null"}}
    return record(
        nodes=edits(record(
            nodeId={"type": "string"},
            componentId=replacement,
            parameters=edits(node["properties"]["parameters"]["items"]),
            removeParameters=edits({"type": "string"}),
        )),
        addNodes=new_nodes,
        connections=edits(record(edgeId=nullable_id, **additions["edges"]["items"]["properties"])),
        disconnect=edits({"type": "string"}),
        events=edits(record(eventId=nullable_id, **additions["timeline"]["items"]["properties"])),
        removeEvents=edits({"type": "string"}),
        summary={"type": "string"},
    )


def _node_explanation_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "explanation": {"type": "string", "minLength": 1, "maxLength": 900},
            "parameterNotes": {
                "type": "array",
                "maxItems": 30,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "parameter": {"type": "string"},
                        "note": {"type": "string", "minLength": 1, "maxLength": 400},
                    },
                    "required": ["parameter", "note"],
                },
            },
            "caveats": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 400}},
        },
        "required": ["explanation", "parameterNotes", "caveats"],
    }


def _clip_summary(output: dict[str, Any]) -> dict[str, Any]:
    """Trim an over-long summary instead of discarding an otherwise valid graph (some adapters ignore maxLength)."""
    summary = output.get("summary")
    if isinstance(summary, str) and len(summary) > 500:
        return {**output, "summary": summary[:499].rstrip() + "…"}
    return output
