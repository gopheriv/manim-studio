"""Service health."""
from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import shutil

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from .. import model_gateway
from ..ai import llm_is_configured
from ..db import database_is_ready
from ..registry import COMPONENT_BY_ID
from ..retrieval.knowledge import knowledge_index

router = APIRouter()


@router.get("/api/health")
def health() -> dict[str, object]:
    try:
        manim_version = importlib.metadata.version("manim")
    except importlib.metadata.PackageNotFoundError:
        manim_version = None
    try:
        database_ready = database_is_ready()
    except SQLAlchemyError:
        database_ready = False
    return {
        "status": "ok" if database_ready else "degraded",
        "databaseReady": database_ready,
        "manimCE": manim_version,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "latex": any(shutil.which(name) for name in ("latex", "pdflatex")),
        "components": len(COMPONENT_BY_ID),
        "knowledgeRecords": len(knowledge_index.records),
        "semanticRetrievalConfigured": knowledge_index.semantic_configured,
        "llmConfigured": llm_is_configured(),
        **model_status(),
    }


@router.get("/api/ready", response_model=None)
def ready() -> JSONResponse:
    """Readiness for the Compose healthcheck, proxies and monitors: 503 until the database answers.

    /api/health stays 200 with details so the editor can show what is degraded.
    """
    try:
        database_ready = database_is_ready()
    except SQLAlchemyError:
        database_ready = False
    return JSONResponse({"status": "ready" if database_ready else "degraded", "databaseReady": database_ready},
                        status_code=200 if database_ready else 503, headers={"cache-control": "no-store"})


def model_status() -> dict[str, object]:
    """Model selection as last checked (no network call; see GET /api/ai/model)."""
    provider = os.environ.get("MANIM_STUDIO_LLM_PROVIDER", "openai").casefold()
    if provider == "codex":
        return {"llmProvider": provider, "llmModel": os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip() or model_gateway.preferred_model(),
                "llmModelPreferred": model_gateway.preferred_model(), "llmModelVerified": None,
                "reasoningEffort": model_gateway.reasoning_effort()}
    if provider != "openai":
        return {"llmProvider": provider, "llmModel": os.environ.get("MANIM_STUDIO_LLM_MODEL", "").strip() or None,
                "llmModelPreferred": None, "llmModelVerified": None, "reasoningEffort": None}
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
    if os.environ.get("MANIM_STUDIO_LLM_PROVIDER", "openai").casefold() == "openai":
        resolution = model_gateway.resolve_openai_model(force=True)
        return {**model_status(), "source": resolution.source, "detail": resolution.detail}
    return {**model_status(), "source": "configured", "detail": ""}


