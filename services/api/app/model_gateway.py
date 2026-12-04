"""OpenAI model selection and reasoning settings.

The preferred model (default ``gpt-6.1-sol``) is checked against ``GET /models`` only when a caller asks for it
(the pipeline and ``GET /api/ai/model``); providers otherwise use the cached choice or the configured id, so
constructing a provider never makes a network call.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

DEFAULT_PREFERRED_MODEL = "gpt-6.1-sol"
DEFAULT_FALLBACK_MODELS = ("gpt-5.2", "gpt-5.1", "gpt-5")
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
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
    return os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip() or DEFAULT_PREFERRED_MODEL


def fallback_models() -> tuple[str, ...]:
    configured = os.environ.get("MANIM_STUDIO_LLM_MODEL_FALLBACKS")
    if configured is None:
        return DEFAULT_FALLBACK_MODELS
    return tuple(item.strip() for item in configured.split(",") if item.strip())


def openai_base_url() -> str:
    return os.environ.get("MANIM_STUDIO_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")


def request_timeout_seconds() -> float:
    try:
        value = float(os.environ.get("MANIM_STUDIO_OPENAI_TIMEOUT_SECONDS", "300"))
    except ValueError:
        return 300.0
    return value if value > 0 else 300.0


def reasoning_effort() -> str | None:
    """Configured effort, or None when disabled (``off``/empty) or unrecognised."""
    value = os.environ.get("MANIM_STUDIO_REASONING_EFFORT", "high").strip().casefold()
    return value if value in REASONING_EFFORTS else None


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
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            resolution = ModelResolution(preferred, preferred, False, "unverified", "OPENAI_API_KEY is not set.")
        else:
            resolution = _resolve_from_listing(base_url, api_key, preferred, fallbacks)
        with _lock:
            _cache = (time.monotonic(), key, resolution)
        return resolution


def _resolve_from_listing(base_url: str, api_key: str, preferred: str, fallbacks: tuple[str, ...]) -> ModelResolution:
    request = urllib.request.Request(f"{base_url}/models", headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        available = {item["id"] for item in payload.get("data", []) if isinstance(item, dict) and isinstance(item.get("id"), str)}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, AttributeError) as error:
        return ModelResolution(preferred, preferred, False, "unverified", f"Model listing unavailable: {error}")
    if not available:
        return ModelResolution(preferred, preferred, False, "unverified", "The model listing was empty.")
    if preferred in available:
        return ModelResolution(preferred, preferred, True, "listed")
    for candidate in fallbacks:
        if candidate in available:
            return ModelResolution(candidate, preferred, True, "fallback", f"{preferred} is not available to this API key.")
    return ModelResolution(preferred, preferred, False, "not_listed",
                           f"Neither {preferred} nor the fallbacks ({', '.join(fallbacks) or 'none'}) are available to this API key.")


def reset_for_tests() -> None:
    global _cache
    with _lock:
        _cache = None
    _reasoning_rejected.clear()
