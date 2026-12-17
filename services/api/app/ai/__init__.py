"""AI provider facade, configuration checks, and backward-compatible exports."""
from __future__ import annotations

import subprocess
import urllib.error
import urllib.request

from ..account_context import hosted_mode
from ..config import get_settings
from .providers.codex import CodexCliProvider, _codex_cli_authenticated, _codex_cli_executable, _npm_native_codex
from .providers.ollama import OllamaProvider
from .providers.openai import OpenAIResponsesProvider, _reasoning_output_reserve
from .schemas import (
    _MAX_PROVIDER_RESPONSE_BYTES,
    GraphGenerationProvider,
    ProviderHTTPError,
    ProviderUnavailable,
    _clip_summary,
    _parameter_value_schema,
    _read_bounded_response,
    _readable_provider_detail,
    _repair_schema,
    _structured_schema,
)


def llm_is_configured() -> bool:
    ai_cfg = get_settings().ai
    provider = ai_cfg.provider
    if provider == "openai":
        # The model defaults to the preferred id (see model_gateway); only the key is required.
        return bool(ai_cfg.openai_api_key)
    if provider == "codex":
        return _codex_cli_authenticated()
    if provider == "ollama":
        return bool(ai_cfg.model)
    return False


def configured_provider() -> GraphGenerationProvider:
    provider = get_settings().ai.provider
    if hosted_mode() and provider != "openai":
        raise ProviderUnavailable("Hosted AI requires the OpenAI API and configured account billing rates.")
    if provider == "openai":
        return OpenAIResponsesProvider()
    if provider == "codex":
        return CodexCliProvider()
    if provider == "ollama":
        return OllamaProvider()
    raise ProviderUnavailable(f"Unsupported LLM provider '{provider}'.")


__all__ = [
    "CodexCliProvider",
    "GraphGenerationProvider",
    "OllamaProvider",
    "OpenAIResponsesProvider",
    "ProviderHTTPError",
    "ProviderUnavailable",
    "_MAX_PROVIDER_RESPONSE_BYTES",
    "_clip_summary",
    "_codex_cli_authenticated",
    "_codex_cli_executable",
    "_npm_native_codex",
    "_parameter_value_schema",
    "_read_bounded_response",
    "_readable_provider_detail",
    "_reasoning_output_reserve",
    "_repair_schema",
    "_structured_schema",
    "configured_provider",
    "llm_is_configured",
    "subprocess",
    "urllib",
]
