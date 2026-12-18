"""OpenAI Responses API adapter using pooled HTTP, server-side credentials, and strict JSON Schema."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from ... import http_client, model_gateway
from ...account_context import account_id
from ...account_quotas import preflight_ai_call, release_ai_call, reserve_ai_call, settle_ai_call
from ...config import get_settings
from ...proposal_runs import (
    exhaust_model_budget_if_spent,
    model_input_count_required,
    proposal_checkpoint,
    record_model_usage,
    reserve_model_call,
)
from ...schemas import (
    GeneratedGraphAddition,
    NodeExplanationContent,
    NodeGraph,
    RepairEdits,
    TimelineEvent,
    ValidationIssue,
)
from ...telemetry import model_usage
from ..prompts import (
    EXPLAIN_NODE_INSTRUCTIONS,
    GENERATE_INSTRUCTIONS,
    REPAIR_INSTRUCTIONS,
    STORYBOARD_INSTRUCTIONS,
)
from ..schemas import (
    ProviderHTTPError,
    ProviderUnavailable,
    _clip_summary,
    _node_explanation_schema,
    _readable_provider_detail,
    _repair_schema,
    _structured_schema,
)


def _reasoning_output_reserve() -> int:
    """Extra output allowance for hidden reasoning tokens, which count against max_output_tokens."""
    return get_settings().ai.reasoning_output_tokens


def _max_response_bytes() -> int:
    from ... import ai as ai_pkg

    return ai_pkg._MAX_PROVIDER_RESPONSE_BYTES


class OpenAIResponsesProvider:
    """OpenAI Responses API adapter using server-side credentials and strict JSON Schema output."""

    _supports_reasoning = True
    timeout_seconds: float = 300.0

    def __init__(self, model: str | None = None) -> None:
        ai_cfg = get_settings().ai
        self.api_key = ai_cfg.openai_api_key
        self.model = model if model is not None else model_gateway.active_model()
        self.base_url = model_gateway.openai_base_url()
        self.timeout_seconds = model_gateway.request_timeout_seconds()
        if not self.api_key or not self.model:
            raise ProviderUnavailable("Set OPENAI_API_KEY (and optionally MANIM_STUDIO_LLM_MODEL) to enable graph generation.")

    def inspect_images(self, instructions: str, context: str, images: list[str], schema: dict[str, Any]) -> dict[str, Any]:
        content = [{"type": "input_text", "text": context}]
        content.extend({"type": "input_image", "image_url": f"data:image/png;base64,{image}", "detail": "high"}
                       for image in images)
        return self._request_json({
            "model": self.model,
            "store": False,
            "max_output_tokens": 1600,
            "input": [{"role": "developer", "content": instructions}, {"role": "user", "content": content}],
            "text": {"format": {"type": "json_schema", "name": "manim_vision_review", "strict": True, "schema": schema}},
        })

    def generate(
        self,
        prompt: str,
        candidates: list[dict[str, Any]],
        existing_graph: NodeGraph,
        existing_timeline: list[TimelineEvent],
        retrieval_evidence: list[dict[str, Any]],
    ) -> GeneratedGraphAddition:
        component_ids = [component["id"] for component in candidates]
        catalog = [
            {
                key: component.get(key)
                for key in (
                    "id", "version", "name", "category", "executionBehavior", "description",
                    "parameters", "inputs", "outputs", "tags", "supportedManimVersions", "dependencies",
                )
            }
            for component in candidates
        ]
        existing = [{"id": node.id, "componentId": node.component_id, "parameters": node.parameters} for node in existing_graph.nodes]
        existing_events = [{"nodeId": event.node_id, "start": event.start, "duration": event.duration} for event in existing_timeline]
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 3000,
            "input": [
                {"role": "developer", "content": GENERATE_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "request": prompt,
                            "components": catalog,
                            "retrievedEvidence": retrieval_evidence,
                            "existingNodes": existing,
                            "existingTimeline": existing_events,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "text": {"format": {"type": "json_schema", "name": "manim_graph_addition", "strict": True, "schema": _structured_schema(component_ids)}},
        }
        output = _clip_summary(self._request_json(request_body))
        try:
            return GeneratedGraphAddition.model_validate(output)
        except ValueError as error:
            raise ProviderUnavailable(f"LLM graph output did not match the required schema: {error}") from error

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
        component_ids = [component["id"] for component in candidates]
        catalog = [
            {
                key: component.get(key)
                for key in ("id", "name", "description", "executionBehavior", "parameters", "inputs", "outputs", "supportedManimVersions")
            }
            for component in candidates
        ]
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 1600,
            "input": [
                {"role": "developer", "content": REPAIR_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "repairRequest": prompt,
                            "issues": [issue.model_dump(mode="json", by_alias=True, exclude_none=True) for issue in issues],
                            "editableScope": editable_scope,
                            "components": catalog,
                            "retrievedEvidence": retrieval_evidence,
                            "currentGraph": graph.model_dump(mode="json", by_alias=True),
                            "currentTimeline": [event.model_dump(mode="json", by_alias=True) for event in timeline],
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "text": {"format": {"type": "json_schema", "name": "manim_repair_edits", "strict": True, "schema": _repair_schema(component_ids)}},
        }
        try:
            return RepairEdits.model_validate(_clip_summary(self._request_json(request_body)))
        except ValueError as error:
            raise ProviderUnavailable(f"LLM repair output did not match the required schema: {error}") from error

    def storyboard(
        self,
        prompt: str,
        candidates: list[dict[str, Any]],
        retrieval_evidence: list[dict[str, Any]],
        scene: dict[str, Any],
    ) -> dict[str, Any]:
        """Plan a mathematical animation as an MSIR storyboard (validated by the caller)."""
        from ...pipeline.msir import storyboard_schema

        component_ids = [component["id"] for component in candidates]
        catalog = [{key: component.get(key) for key in ("id", "name", "category", "description")} for component in candidates]
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 2400,
            "input": [
                {"role": "developer", "content": STORYBOARD_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": json.dumps(
                        {"request": prompt, "components": catalog, "retrievedEvidence": retrieval_evidence, "scene": scene},
                        ensure_ascii=False,
                    ),
                },
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "manim_math_storyboard",
                    "strict": True,
                    "schema": storyboard_schema(component_ids),
                }
            },
        }
        return self._request_json(request_body)

    def explain_node(
        self,
        component: dict[str, Any],
        parameters: dict[str, Any],
        question: str,
        retrieval_evidence: list[dict[str, Any]],
    ) -> NodeExplanationContent:
        request_body = {
            "model": self.model,
            "store": False,
            "max_output_tokens": 1400,
            "input": [
                {"role": "developer", "content": EXPLAIN_NODE_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "question": question,
                            "component": {
                                key: component[key]
                                for key in (
                                    "id", "name", "category", "description", "kind", "parameters",
                                    "inputs", "outputs", "tags", "manimSymbols", "documentationRefs",
                                )
                            },
                            "resolvedParameters": parameters,
                            "retrievedEvidence": retrieval_evidence,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "manim_node_explanation",
                    "strict": True,
                    "schema": _node_explanation_schema(),
                }
            },
        }
        output = self._request_json(request_body)
        try:
            return NodeExplanationContent.model_validate(output)
        except ValueError as error:
            raise ProviderUnavailable(f"LLM node explanation did not match the required schema: {error}") from error

    def _request_json(self, request_body: dict[str, Any]) -> dict[str, Any]:
        repair = request_body["text"]["format"]["name"] == "manim_repair_edits"
        input_count = None
        if account_id.get() is not None or model_input_count_required():
            proposal_checkpoint("repairing" if repair else "proposing")
            count_body = {key: request_body[key] for key in ("model", "input", "text")}
            preflight_ai_call(request_body["model"])
            count = self._post_json("responses/input_tokens", count_body).get("input_tokens")
            if type(count) is not int or count < 0:
                raise ProviderUnavailable("The model endpoint did not return a valid input-token count.")
            input_count = count
        reasoning = model_gateway.reasoning_for(request_body["model"]) if self._supports_reasoning else None
        requested = request_body["max_output_tokens"] + (_reasoning_output_reserve() if reasoning else 0)
        max_output = reserve_model_call(requested, repair=repair, minimum=16, input_tokens=input_count)
        if max_output is None:
            raise ProviderUnavailable("Could not reserve output tokens for this model call.")
        body = {**request_body, "max_output_tokens": max_output}
        if reasoning:
            body["reasoning"] = reasoning
        reservation = reserve_ai_call(request_body["model"], input_count or 0, max_output)
        try:
            payload = self._post_json("responses", body)
        except ProviderHTTPError as error:
            # Models without reasoning controls reject the parameter; retry once without it and remember that.
            if not reasoning or error.status != 400 or "reasoning" not in error.detail.casefold():
                raise
            release_ai_call(reservation, request_body["model"])
            model_gateway.mark_reasoning_rejected(request_body["model"])
            body.pop("reasoning")
            reservation = reserve_ai_call(request_body["model"], input_count or 0, max_output)
            payload = self._post_json("responses", body)
        usage = payload.get("usage")
        settle_ai_call(reservation, request_body["model"], usage)
        if isinstance(usage, dict):
            model_usage("openai", usage.get("input_tokens"), usage.get("output_tokens"))
            record_model_usage(max_output, usage.get("input_tokens"), usage.get("output_tokens"), reserved_input=input_count)
        if payload.get("status") not in {None, "completed"}:
            details = payload.get("incomplete_details")
            if isinstance(details, dict) and details.get("reason") == "max_output_tokens":
                exhaust_model_budget_if_spent(minimum_output=16)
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

    def _post_json(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        limit = _max_response_bytes()
        try:
            payload = http_client.request_json(
                "POST",
                f"{self.base_url}/{endpoint}",
                payload=body,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout_seconds,
                max_bytes=limit,
                urlopen_override=urllib.request.urlopen,
            )
        except http_client.HTTPStatusError as error:
            detail = ""
            try:
                error_payload = json.loads(error.body.decode("utf-8"))
                if isinstance(error_payload, dict) and isinstance(error_payload.get("error"), dict):
                    detail = str(error_payload["error"].get("message", ""))
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
            readable = _readable_provider_detail(detail)
            raise ProviderHTTPError(
                f"LLM provider returned HTTP {error.status}" + (f": {readable}" if readable else "."),
                error.status,
                detail,
            ) from error
        except http_client.HTTPTransportError as error:
            msg = str(error)
            if "exceeded" in msg and "bytes" in msg:
                raise ProviderUnavailable(f"LLM provider response exceeded {limit} bytes.") from error
            raise ProviderUnavailable(f"Could not reach the LLM provider: {error}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise ProviderUnavailable(f"Could not reach the LLM provider: {error}") from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProviderUnavailable("The LLM provider returned invalid JSON.") from error
        if not isinstance(payload, dict):
            raise ProviderUnavailable("The LLM provider returned an invalid response.")
        return payload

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
