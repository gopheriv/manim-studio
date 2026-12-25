"""Centralized, typed environment configuration using Pydantic v2 (zero external settings deps)."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

DEFAULT_CORS_ORIGINS: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
DEFAULT_PREFERRED_MODEL = "gpt-6.1-sol"
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = ("gpt-5.2", "gpt-5.1", "gpt-5")
REASONING_EFFORTS: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh")
VALID_LLM_PROVIDERS: frozenset[str] = frozenset({"openai", "codex", "ollama", "disabled"})
VALID_ACCESS_MODES: frozenset[str] = frozenset({"local", "hosted"})
VALID_QUEUE_MODES: frozenset[str] = frozenset({"local", "celery", "worker", "remote"})
VALID_LOG_FORMATS: frozenset[str] = frozenset({"text", "json"})

_POSITIVE_INT_STARTUP_VARS: tuple[str, ...] = (
    "MANIM_STUDIO_RENDER_WORKERS",
    "MANIM_STUDIO_RENDER_TIMEOUT_SECONDS",
    "MANIM_STUDIO_RENDER_MAX_SECONDS",
    "MANIM_STUDIO_RENDER_STALL_SECONDS",
    "MANIM_STUDIO_PIPELINE_WORKERS",
    "MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS",
    "MANIM_STUDIO_MAX_ASSET_BYTES",
)

_TRACKED_ENV_KEYS: tuple[str, ...] = (
    "DATABASE_URL",
    "MANIM_STUDIO_ACCESS_MODE",
    "MANIM_STUDIO_ROLE",
    "MANIM_STUDIO_DATA_DIR",
    "MANIM_STUDIO_RELEASE",
    "MANIM_STUDIO_CORS_ORIGINS",
    "MANIM_STUDIO_LOG_FORMAT",
    "MANIM_STUDIO_LOG_LEVEL",
    "MANIM_STUDIO_AUTO_CREATE_SCHEMA",
    "MANIM_STUDIO_DB_POOL_SIZE",
    "MANIM_STUDIO_DB_MAX_OVERFLOW",
    "MANIM_STUDIO_DB_POOL_RECYCLE_SECONDS",
    "MANIM_STUDIO_DB_POOL_TIMEOUT_SECONDS",
    "MANIM_STUDIO_DB_CONNECT_TIMEOUT_SECONDS",
    "MANIM_STUDIO_PUBLIC_ORIGIN",
    "MANIM_STUDIO_SELF_SIGNUP",
    "MANIM_STUDIO_API_TOKEN",
    "MANIM_STUDIO_RATE_LIMITS",
    "MANIM_STUDIO_MAX_REQUEST_BYTES",
    "MANIM_STUDIO_MAX_ASSET_BYTES",
    "MANIM_STUDIO_MAX_CONCURRENT_UPLOADS",
    "MANIM_STUDIO_REDIS_RATE_LIMITS",
    "MANIM_STUDIO_RENDER_QUEUE",
    "MANIM_STUDIO_RENDER_WORKERS",
    "MANIM_STUDIO_RENDER_TIMEOUT_SECONDS",
    "MANIM_STUDIO_RENDER_MAX_SECONDS",
    "MANIM_STUDIO_RENDER_STALL_SECONDS",
    "MANIM_STUDIO_CANDIDATE_RENDER_SECONDS",
    "MANIM_STUDIO_RENDER_SANDBOX",
    "MANIM_STUDIO_SANDBOX_SOCKET",
    "MANIM_STUDIO_REDIS_URL",
    "MANIM_STUDIO_CELERY_MAX_TASKS_PER_CHILD",
    "MANIM_STUDIO_RENDERER_URL",
    "MANIM_STUDIO_RENDERER_TOKEN_FILE",
    "MANIM_STUDIO_RENDERER_NAME",
    "MANIM_STUDIO_RENDERER_OFFLINE_SECONDS",
    "MANIM_STUDIO_RENDERER_DISCARD_SECONDS",
    "MANIM_STUDIO_RENDERER_POLL_SECONDS",
    "MANIM_STUDIO_LLM_PROVIDER",
    "MANIM_STUDIO_LLM_MODEL",
    "MANIM_STUDIO_LLM_MODEL_FALLBACKS",
    "OPENAI_API_KEY",
    "MANIM_STUDIO_OPENAI_BASE_URL",
    "MANIM_STUDIO_OPENAI_TIMEOUT_SECONDS",
    "MANIM_STUDIO_REASONING_EFFORT",
    "MANIM_STUDIO_REASONING_OUTPUT_TOKENS",
    "MANIM_STUDIO_CODEX_CLI",
    "MANIM_STUDIO_CODEX_TIMEOUT_SECONDS",
    "MANIM_STUDIO_OLLAMA_URL",
    "MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS",
    "MANIM_STUDIO_VISION_PROVIDER",
    "MANIM_STUDIO_VISION_MODEL",
    "MANIM_STUDIO_PIPELINE_VISION",
    "MANIM_STUDIO_PIPELINE_WORKERS",
    "MANIM_STUDIO_PIPELINE_MAX_ACTIVE",
    "MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS",
    "MANIM_STUDIO_PIPELINE_REPAIR_ROUNDS",
    "MANIM_STUDIO_PROPOSAL_TIMEOUT_SECONDS",
    "MANIM_STUDIO_PROPOSAL_OUTPUT_TOKENS",
    "MANIM_STUDIO_PROPOSAL_COST_LIMIT_USD",
    "MANIM_STUDIO_ACCOUNT_QUEUED_RENDERS",
    "MANIM_STUDIO_ACCOUNT_ACTIVE_RENDERS",
    "MANIM_STUDIO_ACCOUNT_PREVIEWS_PER_MINUTE",
    "MANIM_STUDIO_ACCOUNT_STORAGE_BYTES",
    "MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY",
    "MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY",
    "MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL",
    "MANIM_STUDIO_ACCOUNT_BILLING_MODEL",
    "MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION",
    "MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION",
    "MANIM_STUDIO_ARTIFACT_STORE",
    "MANIM_STUDIO_S3_BUCKET",
    "MANIM_STUDIO_S3_REGION",
    "MANIM_STUDIO_S3_ENDPOINT_URL",
    "MANIM_STUDIO_S3_ACCESS_KEY_ID",
    "MANIM_STUDIO_S3_SECRET_ACCESS_KEY",
    "MANIM_STUDIO_S3_SESSION_TOKEN",
    "MANIM_STUDIO_S3_ADDRESSING_STYLE",
    "MANIM_STUDIO_S3_PREFIX",
    "MANIM_STUDIO_API_DOCS_CACHE",
    "MANIM_STUDIO_EMBEDDING_PROVIDER",
    "MANIM_STUDIO_EMBEDDING_MODEL",
    "MANIM_STUDIO_EMBEDDING_DIMENSIONS",
    "MANIM_STUDIO_QDRANT_URL",
    "MANIM_STUDIO_QDRANT_API_KEY",
    "MANIM_STUDIO_QDRANT_COLLECTION",
    "MANIM_STUDIO_FAILED_RENDER_RETENTION_DAYS",
    "MANIM_STUDIO_LINK_RETENTION_DAYS",
    "MANIM_STUDIO_AI_RUN_RETENTION_DAYS",
    "MANIM_STUDIO_USAGE_RETENTION_DAYS",
)


def source_checkout_root(api_dir: Path) -> Path | None:
    """A source checkout has services/api; the runtime image installs the API directly in /app."""
    return api_dir.parent.parent if api_dir.parts[-2:] == ("services", "api") else None


def _default_data_dir() -> Path:
    api_dir = Path(__file__).resolve().parent.parent
    return (source_checkout_root(api_dir) or api_dir) / "data"


def _env_str(name: str, default: str = "") -> str:
    raw = os.environ.get(name)
    if raw is None:
        return default
    stripped = raw.strip()
    return stripped if stripped else default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as error:
        if minimum == 1 and maximum is None:
            raise ValueError(f"{name} must be a positive integer.") from error
        raise ValueError(f"{name} must be an integer.") from error
    if minimum is not None and value < minimum:
        if minimum == 1 and maximum is None:
            raise ValueError(f"{name} must be a positive integer.")
        raise ValueError(f"{name} must be at least {minimum}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be between {minimum or 0} and {maximum}.")
    return value


def _env_int_soft(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value >= minimum else default


def _env_float_soft(name: str, default: float, *, positive: bool = True) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    if positive and value <= 0:
        return default
    return value


def validate_http_url(name: str, raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    value = raw.strip()
    if any(character.isspace() or ord(character) < 32 for character in value):
        raise ValueError(f"{name} must be a valid http or https URL.")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError(f"{name} must be a valid http or https URL.") from error
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname or (
        port is not None and not 1 <= port <= 65535
    ):
        raise ValueError(f"{name} must be a valid http or https URL.")
    return value.rstrip("/")


class DatabaseSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str = ""
    auto_create_schema: bool = True
    pool_size: int = 10
    max_overflow: int = 20
    pool_recycle_seconds: int = 1800
    pool_timeout_seconds: int = 30
    connect_timeout_seconds: int = 10


class HostedSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    access_mode: Literal["local", "hosted"] = "local"
    role: str = "studio"
    public_origin_raw: str = ""
    self_signup: bool = False
    api_token: str = ""
    rate_limits_raw: str = ""
    max_request_bytes: int = 8 * 1024 * 1024
    max_asset_bytes: int = 100 * 1024 * 1024
    max_concurrent_uploads: int = 3
    redis_rate_limits: bool = False

    @property
    def hosted_mode(self) -> bool:
        return self.access_mode == "hosted"

    @property
    def renderer_role(self) -> bool:
        return self.role == "renderer"


class RenderSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    queue_mode: str = "local"
    max_workers: int = 1
    timeout_seconds: int = 240
    candidate_render_seconds: int = 240
    sandbox_mode: str = ""
    sandbox_socket: str = ""
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_max_tasks_per_child: int = 25
    renderer_url: str = ""
    renderer_token_file: str = ""
    renderer_name: str = ""
    renderer_offline_seconds: float = 600.0
    renderer_discard_seconds: float = 45.0
    renderer_poll_seconds: float = 1.0


class AISettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str = "openai"
    model: str = ""
    fallback_models: tuple[str, ...] = DEFAULT_FALLBACK_MODELS
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_timeout_seconds: float = 300.0
    reasoning_effort: str | None = "high"
    reasoning_output_tokens: int = 24000
    codex_cli: str = ""
    codex_timeout_seconds: int = 300
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_timeout_seconds: int = 300
    vision_provider: str = "openai"
    vision_model: str = ""
    pipeline_vision: bool = True
    pipeline_workers: int = 2
    pipeline_max_active: int = 4
    pipeline_timeout_seconds: int = 1800
    pipeline_repair_rounds: int = 2
    proposal_timeout_seconds: int = 650
    proposal_output_tokens_raw: str = ""
    proposal_cost_limit_usd: str = ""


class StorageSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    backend: str = "local"
    s3_bucket: str = ""
    s3_region: str | None = None
    s3_endpoint_url: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_session_token: str | None = None
    s3_addressing_style: str = "auto"
    s3_prefix: str = ""


class RetrievalSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    api_docs_cache: str = ""
    embedding_provider: str = "openai"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions_raw: str = "1536"
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    qdrant_collection: str = "manim_studio_knowledge"


class TelemetrySettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    log_format: Literal["text", "json"] = "text"
    log_level: str = "INFO"


class StudioSettings(BaseModel):
    """Typed, immutable snapshot of all Manim Studio backend configuration."""

    model_config = ConfigDict(frozen=True)

    data_dir: Path
    release: str | None = None
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    database: DatabaseSettings = DatabaseSettings()
    hosted: HostedSettings = HostedSettings()
    render: RenderSettings = RenderSettings()
    ai: AISettings = AISettings()
    storage: StorageSettings = StorageSettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    telemetry: TelemetrySettings = TelemetrySettings()

    @classmethod
    def from_env(cls) -> StudioSettings:
        raw_access_mode = os.environ.get("MANIM_STUDIO_ACCESS_MODE", "local")
        access_mode: Literal["local", "hosted"] = "hosted" if raw_access_mode == "hosted" else "local"

        raw_data_dir = os.environ.get("MANIM_STUDIO_DATA_DIR")
        data_dir = Path(raw_data_dir).expanduser().resolve() if raw_data_dir else _default_data_dir()

        raw_cors = _env_str("MANIM_STUDIO_CORS_ORIGINS")
        cors_origins = (
            tuple(origin.strip().rstrip("/") for origin in raw_cors.split(",") if origin.strip())
            if raw_cors
            else DEFAULT_CORS_ORIGINS
        )

        raw_fallbacks = os.environ.get("MANIM_STUDIO_LLM_MODEL_FALLBACKS")
        fallbacks = (
            DEFAULT_FALLBACK_MODELS
            if raw_fallbacks is None
            else tuple(item.strip() for item in raw_fallbacks.split(",") if item.strip())
        )

        raw_effort = os.environ.get("MANIM_STUDIO_REASONING_EFFORT", "high").strip().casefold()
        effort = raw_effort if raw_effort in REASONING_EFFORTS else None

        raw_log_format = _env_str("MANIM_STUDIO_LOG_FORMAT", "text").casefold()
        log_format: Literal["text", "json"] = "json" if raw_log_format == "json" else "text"

        raw_pipeline_vision = os.environ.get("MANIM_STUDIO_PIPELINE_VISION", "on").strip().casefold()
        pipeline_vision = raw_pipeline_vision not in {"off", "0", "false", "no"}

        return cls(
            data_dir=data_dir,
            release=_env_str("MANIM_STUDIO_RELEASE") or None,
            cors_origins=cors_origins,
            database=DatabaseSettings(
                url=_env_str("DATABASE_URL"),
                auto_create_schema=_env_bool("MANIM_STUDIO_AUTO_CREATE_SCHEMA", True),
                pool_size=_env_int_soft("MANIM_STUDIO_DB_POOL_SIZE", 10, minimum=1),
                max_overflow=_env_int_soft("MANIM_STUDIO_DB_MAX_OVERFLOW", 20, minimum=0),
                pool_recycle_seconds=_env_int_soft("MANIM_STUDIO_DB_POOL_RECYCLE_SECONDS", 1800, minimum=0),
                pool_timeout_seconds=_env_int_soft("MANIM_STUDIO_DB_POOL_TIMEOUT_SECONDS", 30, minimum=1),
                connect_timeout_seconds=_env_int_soft("MANIM_STUDIO_DB_CONNECT_TIMEOUT_SECONDS", 10, minimum=1),
            ),
            hosted=HostedSettings(
                access_mode=access_mode,
                role=_env_str("MANIM_STUDIO_ROLE", "studio").lower(),
                public_origin_raw=os.environ.get("MANIM_STUDIO_PUBLIC_ORIGIN", "").rstrip("/"),
                self_signup=_env_bool("MANIM_STUDIO_SELF_SIGNUP", False),
                api_token=_env_str("MANIM_STUDIO_API_TOKEN"),
                rate_limits_raw=_env_str("MANIM_STUDIO_RATE_LIMITS"),
                max_request_bytes=_env_int_soft("MANIM_STUDIO_MAX_REQUEST_BYTES", 8 * 1024 * 1024, minimum=1024),
                max_asset_bytes=_env_int_soft("MANIM_STUDIO_MAX_ASSET_BYTES", 100 * 1024 * 1024, minimum=1),
                max_concurrent_uploads=_env_int_soft("MANIM_STUDIO_MAX_CONCURRENT_UPLOADS", 3, minimum=1),
                redis_rate_limits=_env_bool("MANIM_STUDIO_REDIS_RATE_LIMITS", False),
            ),
            render=RenderSettings(
                queue_mode=_env_str("MANIM_STUDIO_RENDER_QUEUE", "local").lower(),
                max_workers=_env_int_soft("MANIM_STUDIO_RENDER_WORKERS", 1, minimum=1),
                timeout_seconds=_env_int_soft("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS", 240, minimum=1),
                candidate_render_seconds=_env_int_soft("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS", 240, minimum=1),
                sandbox_mode=_env_str("MANIM_STUDIO_RENDER_SANDBOX").lower(),
                sandbox_socket=_env_str("MANIM_STUDIO_SANDBOX_SOCKET"),
                redis_url=_env_str("MANIM_STUDIO_REDIS_URL", "redis://127.0.0.1:6379/0"),
                celery_max_tasks_per_child=_env_int_soft("MANIM_STUDIO_CELERY_MAX_TASKS_PER_CHILD", 25, minimum=1),
                renderer_url=_env_str("MANIM_STUDIO_RENDERER_URL"),
                renderer_token_file=_env_str("MANIM_STUDIO_RENDERER_TOKEN_FILE"),
                renderer_name=_env_str("MANIM_STUDIO_RENDERER_NAME"),
                renderer_offline_seconds=_env_float_soft("MANIM_STUDIO_RENDERER_OFFLINE_SECONDS", 600.0),
                renderer_discard_seconds=_env_float_soft("MANIM_STUDIO_RENDERER_DISCARD_SECONDS", 45.0),
                renderer_poll_seconds=_env_float_soft("MANIM_STUDIO_RENDERER_POLL_SECONDS", 1.0),
            ),
            ai=AISettings(
                provider=_env_str("MANIM_STUDIO_LLM_PROVIDER", "openai").casefold(),
                model=_env_str("MANIM_STUDIO_LLM_MODEL"),
                fallback_models=fallbacks,
                openai_api_key=_env_str("OPENAI_API_KEY"),
                openai_base_url=_env_str("MANIM_STUDIO_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
                openai_timeout_seconds=_env_float_soft("MANIM_STUDIO_OPENAI_TIMEOUT_SECONDS", 300.0),
                reasoning_effort=effort,
                reasoning_output_tokens=_env_int_soft("MANIM_STUDIO_REASONING_OUTPUT_TOKENS", 24000, minimum=0),
                codex_cli=_env_str("MANIM_STUDIO_CODEX_CLI"),
                codex_timeout_seconds=_env_int_soft("MANIM_STUDIO_CODEX_TIMEOUT_SECONDS", 300, minimum=1),
                ollama_url=_env_str("MANIM_STUDIO_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
                ollama_timeout_seconds=_env_int_soft("MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS", 300, minimum=1),
                vision_provider=_env_str("MANIM_STUDIO_VISION_PROVIDER", "openai").lower(),
                vision_model=_env_str("MANIM_STUDIO_VISION_MODEL"),
                pipeline_vision=pipeline_vision,
                pipeline_workers=_env_int_soft("MANIM_STUDIO_PIPELINE_WORKERS", 2, minimum=1),
                pipeline_max_active=_env_int_soft("MANIM_STUDIO_PIPELINE_MAX_ACTIVE", 4, minimum=1),
                pipeline_timeout_seconds=_env_int_soft("MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS", 1800, minimum=1),
                pipeline_repair_rounds=min(_env_int_soft("MANIM_STUDIO_PIPELINE_REPAIR_ROUNDS", 2, minimum=1), 4),
                proposal_timeout_seconds=_env_int_soft("MANIM_STUDIO_PROPOSAL_TIMEOUT_SECONDS", 650, minimum=1),
                proposal_output_tokens_raw=_env_str("MANIM_STUDIO_PROPOSAL_OUTPUT_TOKENS"),
                proposal_cost_limit_usd=_env_str("MANIM_STUDIO_PROPOSAL_COST_LIMIT_USD"),
            ),
            storage=StorageSettings(
                backend=_env_str("MANIM_STUDIO_ARTIFACT_STORE", "local").lower(),
                s3_bucket=_env_str("MANIM_STUDIO_S3_BUCKET"),
                s3_region=_env_str("MANIM_STUDIO_S3_REGION") or None,
                s3_endpoint_url=_env_str("MANIM_STUDIO_S3_ENDPOINT_URL") or None,
                s3_access_key_id=os.environ.get("MANIM_STUDIO_S3_ACCESS_KEY_ID") or None,
                s3_secret_access_key=os.environ.get("MANIM_STUDIO_S3_SECRET_ACCESS_KEY") or None,
                s3_session_token=os.environ.get("MANIM_STUDIO_S3_SESSION_TOKEN") or None,
                s3_addressing_style=_env_str("MANIM_STUDIO_S3_ADDRESSING_STYLE", "auto").lower(),
                s3_prefix=os.environ.get("MANIM_STUDIO_S3_PREFIX", ""),
            ),
            retrieval=RetrievalSettings(
                api_docs_cache=_env_str("MANIM_STUDIO_API_DOCS_CACHE"),
                embedding_provider=_env_str("MANIM_STUDIO_EMBEDDING_PROVIDER", "openai").casefold(),
                embedding_model=_env_str("MANIM_STUDIO_EMBEDDING_MODEL", "text-embedding-3-small"),
                embedding_dimensions_raw=_env_str("MANIM_STUDIO_EMBEDDING_DIMENSIONS", "1536"),
                qdrant_url=_env_str("MANIM_STUDIO_QDRANT_URL").rstrip("/"),
                qdrant_api_key=_env_str("MANIM_STUDIO_QDRANT_API_KEY"),
                qdrant_collection=_env_str("MANIM_STUDIO_QDRANT_COLLECTION", "manim_studio_knowledge"),
            ),
            telemetry=TelemetrySettings(
                log_format=log_format,
                log_level=_env_str("MANIM_STUDIO_LOG_LEVEL", "INFO").upper(),
            ),
        )


_cache_lock = threading.Lock()
_cached_fingerprint: tuple[str | None, ...] | None = None
_cached_settings: StudioSettings | None = None


def _env_fingerprint() -> tuple[str | None, ...]:
    return tuple(os.environ.get(key) for key in _TRACKED_ENV_KEYS)


def get_settings() -> StudioSettings:
    """Return cached typed settings, automatically refreshing if tracked env vars changed (e.g. in tests)."""
    global _cached_fingerprint, _cached_settings
    fingerprint = _env_fingerprint()
    with _cache_lock:
        if _cached_settings is not None and _cached_fingerprint == fingerprint:
            return _cached_settings
        settings = StudioSettings.from_env()
        _cached_fingerprint = fingerprint
        _cached_settings = settings
        return settings


def reset_settings_cache() -> None:
    global _cached_fingerprint, _cached_settings
    with _cache_lock:
        _cached_fingerprint = None
        _cached_settings = None


def parse_positive_int_env(name: str, default: int) -> int:
    return _env_int(name, default, minimum=1)


def render_ceiling_seconds(queue_mode: str, timeout_seconds: int) -> int:
    """The longest a render may take while it keeps producing frames. On one's own computer that is 15 minutes; on a
    shared queue it stays at the configured limit, which the worker and the account leases are built around."""
    settings = get_settings()
    hosted = queue_mode in {"celery", "worker"} or settings.hosted.access_mode == "hosted" or bool(settings.render.sandbox_mode)
    default = timeout_seconds if hosted else max(900, timeout_seconds)
    return max(timeout_seconds, parse_positive_int_env("MANIM_STUDIO_RENDER_MAX_SECONDS", default))


def validate_startup_config() -> StudioSettings:
    """Strictly validate startup-critical environment variables before serving traffic."""
    for name in _POSITIVE_INT_STARTUP_VARS:
        _env_int(name, 1, minimum=1)

    raw_access_mode = os.environ.get("MANIM_STUDIO_ACCESS_MODE", "local")
    if raw_access_mode not in VALID_ACCESS_MODES:
        raise ValueError("MANIM_STUDIO_ACCESS_MODE must be local or hosted.")

    raw_provider = os.environ.get("MANIM_STUDIO_LLM_PROVIDER")
    provider = raw_provider.strip().casefold() if raw_provider and raw_provider.strip() else "openai"
    if provider not in VALID_LLM_PROVIDERS:
        allowed = ", ".join(sorted(VALID_LLM_PROVIDERS))
        raise ValueError(f"MANIM_STUDIO_LLM_PROVIDER must be one of: {allowed}.")
    if provider == "openai":
        validate_http_url("MANIM_STUDIO_OPENAI_BASE_URL", os.environ.get("MANIM_STUDIO_OPENAI_BASE_URL"))
    elif provider == "ollama":
        validate_http_url("MANIM_STUDIO_OLLAMA_URL", os.environ.get("MANIM_STUDIO_OLLAMA_URL"))

    raw_log_format = os.environ.get("MANIM_STUDIO_LOG_FORMAT", "").strip().casefold()
    if raw_log_format and raw_log_format not in VALID_LOG_FORMATS:
        raise ValueError("MANIM_STUDIO_LOG_FORMAT must be 'text' or 'json'.")

    return get_settings()
