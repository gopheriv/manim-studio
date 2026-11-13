"""Service health."""
from __future__ import annotations

import importlib.metadata
import importlib.util
import shutil

from fastapi import APIRouter
from sqlalchemy.exc import SQLAlchemyError

from ..ai import llm_is_configured
from ..db import database_is_ready
from ..retrieval.knowledge import knowledge_index
from ..registry import COMPONENT_BY_ID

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
    }


