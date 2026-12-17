"""Local Ollama adapter using pooled HTTP and native JSON Schema-constrained chat output."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from ... import http_client
from ...config import get_settings
from ...proposal_runs import exhaust_model_budget_if_spent, record_model_usage, reserve_model_call
from ...telemetry import model_usage
from ..schemas import ProviderUnavailable, _readable_provider_detail
from .openai import OpenAIResponsesProvider, _max_response_bytes


class OllamaProvider(OpenAIResponsesProvider):
    """Local Ollama adapter using its native API's JSON Schema-constrained chat output."""

    def __init__(self, model: str | None = None) -> None:
        ai_cfg = get_settings().ai
        self.model = model if model is not None else ai_cfg.model
        self.base_url = ai_cfg.ollama_url
        try:
            self.timeout_seconds = int((os.environ.get("MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS") or "").strip() or "300")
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

        messages: list[dict[str, Any]] = []
        for item in input_messages:
            if not isinstance(item, dict):
                raise ProviderUnavailable("The Ollama request contained an unsupported message.")
            role = "system" if item.get("role") == "developer" else item.get("role")
            if role not in {"system", "user", "assistant"}:
                raise ProviderUnavailable("The Ollama request contained an unsupported message role.")
            content = item.get("content")
            if isinstance(content, str):
                messages.append({"role": role, "content": content})
            elif isinstance(content, list) and role == "user":
                text, images = [], []
                for part in content:
                    if part.get("type") == "input_text":
                        text.append(part["text"])
                    elif part.get("type") == "input_image" and part["image_url"].startswith("data:image/png;base64,"):
                        images.append(part["image_url"].split(",", 1)[1])
                    else:
                        raise ProviderUnavailable("The Ollama request contained an unsupported image.")
                messages.append({"role": role, "content": "\n".join(text), "images": images})
            else:
                raise ProviderUnavailable("The Ollama request contained an unsupported message.")
        if not messages or messages[-1]["role"] != "user":
            raise ProviderUnavailable("The Ollama request must end with a user message.")
        messages[0]["content"] += "\nRespond using JSON only and follow the supplied JSON Schema exactly."

        max_output_tokens = reserve_model_call(
            request_body.get("max_output_tokens", 3000),
            repair=text_format.get("name") == "manim_repair_edits",
        )
        if max_output_tokens is None:
            raise ProviderUnavailable("Could not reserve output tokens for Ollama.")
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "options": {"num_predict": max_output_tokens},
        }
        limit = _max_response_bytes()
        try:
            result_payload = http_client.request_json(
                "POST",
                f"{self.base_url}/api/chat",
                payload=payload,
                timeout=self.timeout_seconds,
                max_bytes=limit,
                urlopen_override=urllib.request.urlopen,
            )
        except http_client.HTTPStatusError as error:
            detail = ""
            try:
                error_payload = json.loads(error.body.decode("utf-8"))
                if isinstance(error_payload, dict):
                    detail = str(error_payload.get("error", ""))
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
            raise ProviderUnavailable(
                f"Ollama returned HTTP {error.status}" + (f": {_readable_provider_detail(detail)}" if detail else ".")
            ) from error
        except http_client.HTTPTransportError as error:
            msg = str(error)
            if "exceeded" in msg and "bytes" in msg:
                raise ProviderUnavailable(f"LLM provider response exceeded {limit} bytes.") from error
            raise ProviderUnavailable(f"Could not reach Ollama at {self.base_url}: {error}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise ProviderUnavailable(f"Could not reach Ollama at {self.base_url}: {error}") from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProviderUnavailable("Ollama returned an invalid JSON response.") from error

        if not isinstance(result_payload, dict):
            raise ProviderUnavailable("Ollama response was not a JSON object.")
        model_usage("ollama", result_payload.get("prompt_eval_count"), result_payload.get("eval_count"))
        record_model_usage(max_output_tokens, result_payload.get("prompt_eval_count"), result_payload.get("eval_count"))
        if result_payload.get("error"):
            raise ProviderUnavailable(f"Ollama error: {str(result_payload['error'])[:300]}")
        if result_payload.get("done") is False or result_payload.get("done_reason") == "length":
            if result_payload.get("done_reason") == "length":
                exhaust_model_budget_if_spent()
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
