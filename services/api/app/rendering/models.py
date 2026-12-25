"""Render job DTOs, idempotency keys, domain exceptions, and response mappers."""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..account_context import account_id
from ..schemas import (
    RenderJobResponse,
    RenderProgress,
    RenderRange,
    RenderRequest,
    RenderReuse,
    RenderStage,
    ValidationIssue,
)
from ..visual.contract import VisualStatus

JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]

_DISPATCH_LOCK = hashlib.sha256(b"render-dispatch").hexdigest()
_EXECUTION_LOCK = hashlib.sha256(b"render-execution").hexdigest()
_NATIVE_LOCK = hashlib.sha256(b"render-native-process").hexdigest()
_MAX_DISPATCH_ATTEMPTS = 5
_MAX_RENDER_ATTEMPTS = 2
_INTERRUPTION_LIMIT_MESSAGE = "The render was interrupted again. Start a new render to try again."
_CANDIDATE_BUDGET_MESSAGE = "The candidate render used its time budget."


class CandidateRenderBudgetExceeded(TimeoutError):
    pass


class RenderQueueUnavailable(RuntimeError):
    pass


class RenderStillActive(RuntimeError):
    """A queued or running render cannot be deleted until it is cancelled and has stopped."""


class RenderSubmissionConflict(ValueError):
    pass


class PreviewRenderFailed(RuntimeError):
    def __init__(self, message: str, diagnostics: list[ValidationIssue]) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


def _candidate_budget_remaining(deadline: datetime | None, default: float) -> float:
    if deadline is None:
        return default
    remaining = (deadline - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        raise CandidateRenderBudgetExceeded(_CANDIDATE_BUDGET_MESSAGE)
    return min(remaining, default)


def _candidate_budget_issue() -> ValidationIssue:
    return ValidationIssue(code="render.budget_exhausted", message=_CANDIDATE_BUDGET_MESSAGE)


class RenderJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    status: JobStatus
    stage: RenderStage = "queued"
    attempt: int | None = None
    created_at: datetime
    updated_at: datetime
    message: str | None = None
    project_id: str | None = None
    scene_id: str | None = None
    revision: str | None = None
    scene_name: str | None = None
    diagnostics: list[ValidationIssue] = Field(default_factory=list)
    has_manifest: bool = False
    visual_status: VisualStatus | None = None
    visual_finding_count: int = 0
    budget_seconds: int | None = None
    budget_deadline: datetime | None = None
    has_audio: bool = False
    has_subtitles: bool = False
    progress: RenderProgress | None = None
    reused: RenderReuse | None = None
    renderer_backend: Literal["cairo", "opengl"] | None = None
    formulas: Literal["latex", "builtin"] | None = None  # Only set for a render without LaTeX.
    render_range: RenderRange | None = None  # Only set for a render of a part of the scene.
    limit_seconds: int | None = None
    renderer_name: str | None = None


class _WakeEvent(threading.Event):
    """Event that also signals a shared wakeup event whenever set."""

    def __init__(self, wake: threading.Event) -> None:
        super().__init__()
        self._wake = wake

    def set(self) -> None:
        super().set()
        self._wake.set()


class _ActiveJob:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self._wake = threading.Event()
        self.cancelled: threading.Event = _WakeEvent(self._wake)
        self.stopping: threading.Event = _WakeEvent(self._wake)
        self.future: Future[None] | None = None

    def wait(self, timeout: float) -> bool:
        """Sleep up to ``timeout`` seconds, waking immediately on user cancel or server shutdown."""
        if self.cancelled.is_set() or self.stopping.is_set():
            return True
        return self._wake.wait(timeout)


def unset_options(request: RenderRequest) -> set[str]:
    """Options added after the first release. At their default they are left out, so retry keys stay valid across an
    update and an older remote renderer, which refuses unknown fields, still accepts the request."""
    defaults = {"approved_run_id": None, "force_rerender": False, "formulas": None, "render_range": None}
    return {name for name, value in defaults.items() if getattr(request, name) == value}


@dataclass(frozen=True)
class RenderSubmission:
    key_hash: str
    request_hash: str

    @classmethod
    def from_request(cls, key: str, request: RenderRequest, project_id: str | None) -> RenderSubmission:
        payload = request.model_dump(
            mode="json",
            by_alias=True,
            exclude=unset_options(request),
        )
        payload["projectId"] = project_id
        for event, snapshot in zip(request.timeline, payload["timeline"], strict=True):
            # Omitted timeline IDs are generated independently on each request.
            if "id" not in event.model_fields_set:
                snapshot.pop("id")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        owner = account_id.get()
        scoped_key = f"{owner}:{key}" if owner is not None else key
        return cls(hashlib.sha256(scoped_key.encode()).hexdigest(), hashlib.sha256(canonical.encode()).hexdigest())


def job_response(job: RenderJob) -> RenderJobResponse:
    artifact = f"/api/renders/{job.id}/artifacts" if job.status == "succeeded" else None
    return RenderJobResponse(
        id=job.id,
        status=job.status,
        stage=job.stage,
        attempt=job.attempt,
        createdAt=job.created_at,
        updatedAt=job.updated_at,
        projectId=job.project_id,
        sceneId=job.scene_id,
        revision=job.revision,
        sceneName=job.scene_name,
        message=job.message,
        artifactUrl=artifact,
        logsUrl=f"/api/renders/{job.id}/logs",
        diagnostics=job.diagnostics,
        manifestUrl=f"/api/renders/{job.id}/manifest" if job.status == "succeeded" and job.has_manifest else None,
        visualStatus=job.visual_status if job.status == "succeeded" else None,
        visualFindingCount=job.visual_finding_count if job.status == "succeeded" else 0,
        budgetSeconds=job.budget_seconds,
        budgetDeadline=job.budget_deadline,
        hasAudio=job.has_audio if job.status == "succeeded" else False,
        subtitlesUrl=f"/api/renders/{job.id}/subtitles.vtt" if job.status == "succeeded" and job.has_subtitles else None,
        progress=job.progress if job.status != "queued" else None,
        reused=job.reused if job.status == "succeeded" else None,
        rendererBackend=job.renderer_backend,
        formulas=job.formulas,
        renderRange=job.render_range,
        limitSeconds=job.limit_seconds,
        rendererName=job.renderer_name,
    )
