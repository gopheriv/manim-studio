"""Modular rendering package preserving full backward compatibility with ``app.rendering``."""
from __future__ import annotations

import subprocess
from uuid import uuid4

from ..db import session_scope
from ..models import RenderJobRecord, RenderSubmissionRecord
from ..render_cache import atomic_json
from ..render_identity import capture_environment, render_identity, verify_video
from .diagnostics import SANDBOX_BUSY, _record_sandbox_memory, _runtime_diagnostics, sandbox_required
from .manager import RenderManager
from .models import (
    _DISPATCH_LOCK,
    _EXECUTION_LOCK,
    _NATIVE_LOCK,
    CandidateRenderBudgetExceeded,
    JobStatus,
    PreviewRenderFailed,
    RenderJob,
    RenderQueueUnavailable,
    RenderStillActive,
    RenderSubmission,
    RenderSubmissionConflict,
    _ActiveJob,
    job_response,
)
from .repository import _another_account_is_waiting

__all__ = [
    "SANDBOX_BUSY",
    "CandidateRenderBudgetExceeded",
    "JobStatus",
    "PreviewRenderFailed",
    "RenderJob",
    "RenderJobRecord",
    "RenderManager",
    "RenderQueueUnavailable",
    "RenderStillActive",
    "RenderSubmission",
    "RenderSubmissionConflict",
    "RenderSubmissionRecord",
    "_ActiveJob",
    "_DISPATCH_LOCK",
    "_EXECUTION_LOCK",
    "_NATIVE_LOCK",
    "_another_account_is_waiting",
    "_record_sandbox_memory",
    "_runtime_diagnostics",
    "atomic_json",
    "capture_environment",
    "job_response",
    "render_identity",
    "sandbox_required",
    "session_scope",
    "subprocess",
    "uuid4",
    "verify_video",
]
