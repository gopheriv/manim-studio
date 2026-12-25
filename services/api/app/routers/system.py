"""Service health, readiness, renderer status, model status, and internal Prometheus metrics."""
from __future__ import annotations

import asyncio
import importlib.metadata
import shutil
from datetime import UTC, datetime
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .. import api_support, model_gateway
from ..ai import llm_is_configured
from ..config import get_settings
from ..db import database_is_ready, session_scope
from ..engine import renderer_capabilities
from ..models import RenderJobRecord
from ..observability.metrics import render_prometheus
from ..registry import COMPONENT_BY_ID
from ..remote_renderer import (
    RendererUnavailable,
    local_renderer_configurable,
    remote_queue,
    renderer_role,
    renderer_status,
    save_runtime_override,
    test_renderer_connection,
)
from ..retrieval.knowledge import knowledge_index
from ..schemas import RendererConfigUpdateRequest, RendererConnectionTestRequest

router = APIRouter()


@lru_cache(maxsize=1)
def _manim_version() -> str | None:
    try:
        return importlib.metadata.version("manim")
    except importlib.metadata.PackageNotFoundError:
        return None


@lru_cache(maxsize=1)
def _system_tools() -> tuple[bool, bool]:
    return (
        shutil.which("ffmpeg") is not None,
        any(shutil.which(name) for name in ("latex", "pdflatex")),
    )


def _check_database() -> bool:
    try:
        return database_is_ready()
    except SQLAlchemyError:
        return False


def _check_broker() -> bool:
    settings = get_settings()
    try:
        import redis

        client = redis.Redis.from_url(settings.render.redis_url, socket_connect_timeout=1.5, socket_timeout=1.5)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception:
        return False


def _oldest_queued_seconds() -> float | None:
    """How long the oldest queued render has waited, over all accounts. None when the database does not answer."""
    try:
        with session_scope() as session:
            queued = session.scalar(select(func.min(RenderJobRecord.created_at)).where(RenderJobRecord.status == "queued"))
    except SQLAlchemyError:
        return None
    if queued is None:
        return 0.0
    return max(0.0, (datetime.now(UTC) - (queued if queued.tzinfo else queued.replace(tzinfo=UTC))).total_seconds())


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Internal Prometheus text exposition endpoint (blocked from public ingress by Nginx)."""
    active = len(getattr(api_support.render_manager, "active", ()))
    return Response(
        content=render_prometheus(active_renders=active, queue_age=await asyncio.to_thread(_oldest_queued_seconds)),
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/health")
async def health() -> dict[str, object]:
    database_ready = await asyncio.to_thread(_check_database)
    ffmpeg_ok, latex_ok = _system_tools()
    return {
        "status": "ok" if database_ready else "degraded",
        "databaseReady": database_ready,
        "manimCE": _manim_version(),
        "ffmpeg": ffmpeg_ok,
        "latex": latex_ok,
        "components": len(COMPONENT_BY_ID),
        "knowledgeRecords": len(knowledge_index.records),
        "semanticRetrievalConfigured": knowledge_index.semantic_configured,
        "llmConfigured": llm_is_configured(),
        "renderMode": "remote" if remote_queue() else "local",
        **model_status(),
    }


@router.get("/api/renderer")
def renderer(refresh: bool = False) -> dict[str, object]:
    """Whether this editor can render now, and why not. In remote mode this checks the private renderer (cached a few
    seconds); the editor shows the reason and keeps editing, saving and Fast geometry available."""
    if renderer_role():
        raise HTTPException(status_code=404, detail="Not found")
    status = dict(renderer_status(refresh=refresh))
    if status["mode"] == "local":
        status["manimCE"] = _manim_version()
        status["available"] = status["online"] = status["manimCE"] is not None
        status["detail"] = None if status["available"] else "ManimCE is not installed in the API environment."
        status["latex"] = renderer_capabilities()["tex"]
    return status


@router.put("/api/renderer/config")
def update_renderer_config(request: RendererConfigUpdateRequest) -> dict[str, object]:
    """Configure local vs remote/Colab renderer and default backend (local workspace mode only)."""
    if renderer_role():
        raise HTTPException(status_code=404, detail="Not found")
    if not local_renderer_configurable():
        raise HTTPException(status_code=403, detail="Renderer settings can only be changed in local workspace mode.")
    try:
        saved = save_runtime_override(
            queue_mode=request.queue_mode,
            default_backend=request.default_backend,
            default_formulas=request.default_formulas,
            url=request.url,
            name=request.name,
            token=request.token,
            token_file=request.token_file,
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except (ValueError, RendererUnavailable) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    api_support.render_manager.reconfigure_queue_mode(saved["queueMode"])
    return renderer()


@router.post("/api/renderer/test")
def probe_renderer_connection(request: RendererConnectionTestRequest) -> dict[str, object]:
    """Test connectivity and compatibility of a private or Colab remote renderer without saving."""
    if renderer_role():
        raise HTTPException(status_code=404, detail="Not found")
    if not local_renderer_configurable():
        raise HTTPException(status_code=403, detail="Renderer testing is only available in local workspace mode.")
    try:
        return test_renderer_connection(
            url=request.url,
            name=request.name,
            token=request.token,
            token_file=request.token_file,
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except (ValueError, RendererUnavailable) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/api/renderer/identity")
def renderer_identity() -> dict[str, object]:
    """On the private renderer: what the editor checks before it sends work (role, release, Manim, sandbox)."""
    if not renderer_role():
        raise HTTPException(status_code=404, detail="Not found")
    from ..compiler import compiler_version
    from ..rendering import sandbox_required

    settings = get_settings()
    sandboxed = sandbox_required() and bool(settings.render.sandbox_socket)
    return {
        "role": "renderer",
        "compilerVersion": compiler_version(),
        "manimCE": _manim_version(),
        "sandbox": "container" if sandboxed else "process",
        "release": settings.release,
        "latex": renderer_capabilities()["tex"],
        "backends": renderer_capabilities(),
    }


@router.get("/api/ready", response_model=None)
async def ready() -> JSONResponse:
    """Readiness for the Compose healthcheck, proxies and monitors: 503 until required backends answer.

    /api/health stays 200 with details so the editor can show what is degraded.
    """
    database_ready = await asyncio.to_thread(_check_database)
    settings = get_settings()
    if settings.render.queue_mode == "celery":
        broker_ready = await asyncio.to_thread(_check_broker)
        is_ready = database_ready and broker_ready
        return JSONResponse(
            {"status": "ready" if is_ready else "degraded", "databaseReady": database_ready, "brokerReady": broker_ready},
            status_code=200 if is_ready else 503,
            headers={"cache-control": "no-store"},
        )
    return JSONResponse(
        {"status": "ready" if database_ready else "degraded", "databaseReady": database_ready},
        status_code=200 if database_ready else 503,
        headers={"cache-control": "no-store"},
    )


def model_status() -> dict[str, object]:
    """Model selection as last checked (no network call; see GET /api/ai/model)."""
    ai_cfg = get_settings().ai
    provider = ai_cfg.provider
    if provider == "codex":
        return {
            "llmProvider": provider,
            "llmModel": ai_cfg.model or model_gateway.preferred_model(),
            "llmModelPreferred": model_gateway.preferred_model(),
            "llmModelVerified": None,
            "reasoningEffort": model_gateway.reasoning_effort(),
        }
    if provider != "openai":
        return {
            "llmProvider": provider,
            "llmModel": ai_cfg.model or None,
            "llmModelPreferred": None,
            "llmModelVerified": None,
            "reasoningEffort": None,
        }
    resolution = model_gateway.cached_resolution()
    model = model_gateway.active_model()
    return {
        "llmProvider": provider,
        "llmModel": model,
        "llmModelPreferred": model_gateway.preferred_model(),
        "llmModelVerified": resolution.verified if resolution else None,
        "reasoningEffort": None if model_gateway.reasoning_rejected(model) else model_gateway.reasoning_effort(),
    }


@router.get("/api/ai/model")
def check_model() -> dict[str, object]:
    """Check the preferred model against the provider's model listing and report the model calls will use."""
    if get_settings().ai.provider == "openai":
        resolution = model_gateway.resolve_openai_model(force=True)
        return {**model_status(), "source": resolution.source, "detail": resolution.detail}
    return {**model_status(), "source": "configured", "detail": ""}
