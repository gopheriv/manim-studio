"""OpenAI model selection and reasoning settings.

The preferred model (default ``gpt-6.1-sol``) is checked against ``GET /models`` only when a caller asks for it
(the pipeline and ``GET /api/ai/model``); providers otherwise use the cached choice or the configured id, so
constructing a provider never makes a network call.
"""
from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import http_client
from .config import (
    DEFAULT_FALLBACK_MODELS,
    DEFAULT_PREFERRED_MODEL,
    REASONING_EFFORTS,
    get_settings,
)

__all__ = [
    "DEFAULT_FALLBACK_MODELS",
    "DEFAULT_PREFERRED_MODEL",
    "REASONING_EFFORTS",
    "ModelResolution",
    "active_model",
    "cached_resolution",
    "fallback_models",
    "mark_reasoning_rejected",
    "openai_base_url",
    "preferred_model",
    "reasoning_effort",
    "reasoning_for",
    "reasoning_rejected",
    "request_timeout_seconds",
    "reset_for_tests",
    "resolve_openai_model",
]

_CACHE_SECONDS = 600
# A forced check (GET /api/ai/model) reuses a result this recent, so repeated requests cannot drive provider calls.
_FORCED_CHECK_SECONDS = 60


@dataclass(frozen=True)
class ModelResolution:
    model: str
    preferred: str
    verified: bool
    source: str  # "listed" | "fallback" | "unverified" | "not_listed"
    detail: str = ""


_lock = threading.Lock()
_refresh_lock = threading.Lock()  # One provider listing at a time; concurrent callers reuse its result.
_cache: tuple[float, tuple[str, str, tuple[str, ...]], ModelResolution] | None = None
_reasoning_rejected: set[str] = set()


def preferred_model() -> str:
    return get_settings().ai.model or DEFAULT_PREFERRED_MODEL


def fallback_models() -> tuple[str, ...]:
    return get_settings().ai.fallback_models


def openai_base_url() -> str:
    return get_settings().ai.openai_base_url


def request_timeout_seconds() -> float:
    return get_settings().ai.openai_timeout_seconds


def reasoning_effort() -> str | None:
    """Configured effort, or None when disabled (``off``/empty) or unrecognised."""
    return get_settings().ai.reasoning_effort


def reasoning_for(model: str) -> dict[str, str] | None:
    effort = reasoning_effort()
    if effort is None or model in _reasoning_rejected:
        return None
    return {"effort": effort}


def mark_reasoning_rejected(model: str) -> None:
    _reasoning_rejected.add(model)


def reasoning_rejected(model: str) -> bool:
    return model in _reasoning_rejected


def _key() -> tuple[str, str, tuple[str, ...]]:
    return openai_base_url(), preferred_model(), fallback_models()


def active_model() -> str:
    """The model providers should call: the cached resolution when it is current, else the configured id."""
    with _lock:
        if _cache and _cache[1] == _key() and time.monotonic() - _cache[0] < _CACHE_SECONDS:
            return _cache[2].model
    return preferred_model()


def cached_resolution() -> ModelResolution | None:
    with _lock:
        if _cache and _cache[1] == _key():
            return _cache[2]
    return None


def resolve_openai_model(*, force: bool = False) -> ModelResolution:
    """Pick the preferred model if the API lists it, else the first listed fallback.

    If the listing is unavailable (no key, compatible servers without /models, network errors) the configured id
    is used unverified; the first model call then reports any problem.
    """
    global _cache
    key = _key()
    max_age = _FORCED_CHECK_SECONDS if force else _CACHE_SECONDS

    def current() -> ModelResolution | None:
        with _lock:
            if _cache and _cache[1] == key and time.monotonic() - _cache[0] < max_age:
                return _cache[2]
        return None

    if (resolution := current()) is not None:
        return resolution
    with _refresh_lock:
        if (resolution := current()) is not None:  # Another request refreshed it while this one waited.
            return resolution
        base_url, preferred, fallbacks = key
        api_key = get_settings().ai.openai_api_key
        if not api_key:
            resolution = ModelResolution(preferred, preferred, False, "unverified", "OPENAI_API_KEY is not set.")
        else:
            resolution = _resolve_from_listing(base_url, api_key, preferred, fallbacks)
        with _lock:
            _cache = (time.monotonic(), key, resolution)
        return resolution


def _resolve_from_listing(base_url: str, api_key: str, preferred: str, fallbacks: tuple[str, ...]) -> ModelResolution:
    try:
        payload = http_client.request_json(
            "GET",
            f"{base_url}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
            urlopen_override=urllib.request.urlopen,
        )
        available = {item["id"] for item in payload.get("data", []) if isinstance(item, dict) and isinstance(item.get("id"), str)}
    except (http_client.HTTPTransportError, urllib.error.URLError, TimeoutError, OSError, ValueError, AttributeError) as error:
        return ModelResolution(preferred, preferred, False, "unverified", f"Model listing unavailable: {error}")
    if not available:
        return ModelResolution(preferred, preferred, False, "unverified", "The model listing was empty.")
    if preferred in available:
        return ModelResolution(preferred, preferred, True, "listed")
    for candidate in fallbacks:
        if candidate in available:
            return ModelResolution(candidate, preferred, True, "fallback", f"{preferred} is not available to this API key.")
    return ModelResolution(
        preferred,
        preferred,
        False,
        "not_listed",
        f"Neither {preferred} nor the fallbacks ({', '.join(fallbacks) or 'none'}) are available to this API key.",
    )


def reset_for_tests() -> None:
    global _cache
    with _lock:
        _cache = None
    _reasoning_rejected.clear()
