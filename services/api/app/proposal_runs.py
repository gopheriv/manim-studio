"""Persist reviewable proposal runs and stop them between bounded operations."""
from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import model_gateway
from .config import get_settings
from .db import session_scope
from .errors import AppError, ConflictError, NotFoundError, QuotaExceededError, ServiceUnavailableError
from .graph_patches import AIProposalRequest, GraphProposalReview, PatchApplication, PatchConflict, editor_revision
from .models import ProposalRunRecord, RenderJobRecord
from .schemas import RenderJobResponse, StrictModel

PipelinePhase = Literal["storyboarding", "lowering", "simulating", "rendering_preview", "inspecting"]
ActivePhase = Literal["created", "retrieving", "proposing", "validating", "repairing", PipelinePhase]
StopStatus = Literal["cancelled", "superseded"]
ReviewStatus = Literal["applied", "committed", "rejected"]
RunStatus = Literal[ActivePhase, StopStatus, ReviewStatus, "ready_for_review", "failed", "budget_exhausted"]
_ACTIVE = ("created", "retrieving", "proposing", "validating", "repairing",
           "storyboarding", "lowering", "simulating", "rendering_preview", "inspecting")
_run_id: ContextVar[str | None] = ContextVar("proposal_run_id", default=None)


class ModelUsage(StrictModel):
    output_limit: int | None = Field(default=None, alias="outputLimit")
    output_charged: int = Field(default=0, alias="outputCharged")
    reported_input_tokens: int = Field(default=0, alias="reportedInputTokens")
    reported_output_tokens: int = Field(default=0, alias="reportedOutputTokens")
    calls: int = 0
    calls_with_usage: int = Field(default=0, alias="callsWithUsage")
    repair_calls: int = Field(default=0, alias="repairCalls")


class ModelCost(StrictModel):
    limit_usd: Decimal = Field(alias="limitUsd")
    input_usd_per_million: Decimal = Field(alias="inputUsdPerMillion")
    output_usd_per_million: Decimal = Field(alias="outputUsdPerMillion")
    charged_usd: Decimal = Field(default=Decimal(0), alias="chargedUsd")

    def price(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (input_tokens * self.input_usd_per_million + output_tokens * self.output_usd_per_million) / 1_000_000


class ProposalRun(StrictModel):
    id: str
    status: RunStatus
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    expires_at: datetime = Field(alias="expiresAt")
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId")
    base_revision: str | None = Field(default=None, alias="baseRevision")
    mode: Literal["generate", "repair", "pipeline"] | None = None
    provider: str | None = None
    model: str | None = None
    failure_status: int | None = Field(default=None, alias="failureStatus")
    committed_revision_id: str | None = Field(default=None, alias="committedRevisionId")
    candidate_render_job_id: str | None = Field(default=None, alias="candidateRenderJobId")
    candidate_render: RenderJobResponse | None = Field(default=None, alias="candidateRender")
    parent_run_id: str | None = Field(default=None, alias="parentRunId")
    repair_run_id: str | None = Field(default=None, alias="repairRunId")
    model_usage: ModelUsage | None = Field(default=None, alias="modelUsage")
    model_cost: ModelCost | None = Field(default=None, alias="modelCost")
    proposal: GraphProposalReview | None = None
    pipeline: dict[str, Any] | None = None


class StopProposalRun(StrictModel):
    status: StopStatus


def _now() -> datetime:
    return datetime.now(UTC)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _expire(session, run_id: str, now: datetime) -> None:
    # 408 tells a timed-out run apart from one that used its model budget (429).
    session.execute(update(ProposalRunRecord).where(
        ProposalRunRecord.id == run_id, ProposalRunRecord.status.in_(_ACTIVE), ProposalRunRecord.expires_at <= now,
    ).values(status="budget_exhausted", failure_status=408, updated_at=now))


def _view(run: ProposalRunRecord) -> ProposalRun:
    return ProposalRun(id=run.id, status=run.status, createdAt=_utc(run.created_at), updatedAt=_utc(run.updated_at),
                       expiresAt=_utc(run.expires_at), failureStatus=run.failure_status, proposal=run.result,
                       **{key: value for key, value in run.context.items() if key != "prompt"})


def read_proposal_run(run_id: str) -> ProposalRun | None:
    with session_scope() as session:
        _expire(session, run_id, _now())
        run = session.get(ProposalRunRecord, run_id)
        return _view(run) if run is not None else None


def interrupted_pipeline_candidates() -> list[str]:
    """Runs whose owner must be checked, including stopped runs with an unfinished owned render."""
    unfinished = select(RenderJobRecord.request_data["pipelineRunId"].as_string()).where(
        RenderJobRecord.status.in_(("queued", "running")),
    )
    with session_scope() as session:
        return list(session.scalars(select(ProposalRunRecord.id).where(
            ProposalRunRecord.context["mode"].as_string() == "pipeline",
            ProposalRunRecord.status.in_(_ACTIVE)
            | (ProposalRunRecord.status.in_(("cancelled", "superseded", "budget_exhausted", "failed"))
               & ProposalRunRecord.id.in_(unfinished)),
        )))


def owned_render_ids(run: ProposalRun) -> list[str]:
    with session_scope() as session:
        durable_ids = session.scalars(select(RenderJobRecord.id).where(
            RenderJobRecord.request_data["pipelineRunId"].as_string() == run.id,
            RenderJobRecord.status.in_(("queued", "running")),
        )).all()
    return list(dict.fromkeys(job_id for job_id in (
        *durable_ids, *(run.pipeline or {}).get("renders", []), run.candidate_render_job_id,
    ) if job_id))


def active_pipeline_render_owner(session: Session, run_id: str) -> None:
    """Serialize an owned render's submission with Stop and timeout before the job can be dispatched."""
    now = _now()
    changed = session.execute(update(ProposalRunRecord).where(
        ProposalRunRecord.id == run_id,
        ProposalRunRecord.status.in_(_ACTIVE),
        ProposalRunRecord.expires_at > now,
    ).values(updated_at=now))
    if changed.rowcount != 1:
        raise ConflictError("This proposal run has stopped.")


def current_proposal_run_id() -> str | None:
    return _run_id.get()


def interrupt_pipeline_run(run_id: str) -> None:
    with session_scope() as session:
        run = session.get(ProposalRunRecord, run_id)
        if run is None or run.status not in _ACTIVE:
            return
        context = {**run.context, "pipeline": {
            "stage": "storyboarding", "log": [], "autoFixes": [], "repairs": [], "beats": [],
            **(run.context.get("pipeline") or {}),
            "error": "The API stopped before this run was finished. Start a new run to try again.",
        }}
        session.execute(update(ProposalRunRecord).where(
            ProposalRunRecord.id == run_id, ProposalRunRecord.status.in_(_ACTIVE),
        ).values(status="failed", result=None, failure_status=503, updated_at=_now(), context=context))


def stop_proposal_run(run_id: str, status: StopStatus) -> ProposalRun:
    now = _now()
    # A stop may arrive before the proposal POST. Reserve its ID so the
    # delayed request sees the terminal decision before it calls a provider.
    with session_scope() as session:
        try:
            with session.begin_nested():
                session.add(ProposalRunRecord(id=run_id, status=status, context={}, created_at=now,
                                              updated_at=now, expires_at=now))
        except IntegrityError:
            _expire(session, run_id, now)
            session.execute(update(ProposalRunRecord).where(
                ProposalRunRecord.id == run_id, ProposalRunRecord.status.in_((*_ACTIVE, "ready_for_review")),
            ).values(status=status, updated_at=now, result=None))
        run = session.get(ProposalRunRecord, run_id)
        if run is None:
            raise NotFoundError("Proposal run not found.")
        return _view(run)


def reject_proposal_run(run_id: str) -> ProposalRun:
    with session_scope() as session:
        session.execute(update(ProposalRunRecord).where(
            ProposalRunRecord.id == run_id, ProposalRunRecord.status == "ready_for_review",
        ).values(status="rejected", updated_at=_now()))
        run = session.get(ProposalRunRecord, run_id)
        if run is None:
            raise LookupError("Proposal run not found.")
        if run.status != "rejected":
            raise PatchConflict("This proposal run is no longer available for review.")
        return _view(run)


def link_candidate_render(session: Session, run_id: str, job_id: str) -> None:
    """Link the job in its submission transaction, before dispatch."""
    run = session.get(ProposalRunRecord, run_id)
    if run is None:
        raise LookupError("Proposal run not found.")
    changed = session.execute(update(ProposalRunRecord).where(
        ProposalRunRecord.id == run_id,
        ProposalRunRecord.status == "ready_for_review",
        ProposalRunRecord.context["candidateRenderJobId"].as_string().is_(None),
    ).values(context={**run.context, "candidateRenderJobId": job_id}, updated_at=_now()))
    if changed.rowcount != 1:
        raise PatchConflict("This proposal cannot start another candidate render.")


def store_candidate_repair(parent: ProposalRun, proposal: GraphProposalReview) -> GraphProposalReview:
    """Publish one repair review and retire the original in the same transaction."""
    now = _now()
    repair_id = uuid4()
    proposal = proposal.model_copy(update={"run_id": repair_id})
    with session_scope() as session:
        changed = session.execute(update(ProposalRunRecord).where(
            ProposalRunRecord.id == parent.id, ProposalRunRecord.status == "ready_for_review",
            ProposalRunRecord.context["candidateRenderJobId"].as_string() == parent.candidate_render_job_id,
        ).values(status="superseded", updated_at=now))
        if changed.rowcount != 1:
            raise PatchConflict("This proposal already has a decision or a repair review.")
        original = session.get(ProposalRunRecord, parent.id)
        if original is None:
            raise PatchConflict("Proposal run no longer exists.")
        original.context = {**original.context, "repairRunId": str(repair_id)}
        context = {key: original.context[key] for key in ("projectId", "sceneId", "baseRevision", "prompt")}
        context.update(mode="repair", parentRunId=parent.id)
        session.add(ProposalRunRecord(id=str(repair_id), status="ready_for_review", context=context,
                                      created_at=now, updated_at=now, expires_at=now,
                                      result=proposal.model_dump(mode="json", by_alias=True)))
    return proposal


def record_proposal_approval(session: Session, application: PatchApplication, ir_digest: str, *,
                             committed_revision_id: str | None = None) -> None:
    """Record approval only for the exact patch and scope returned by the run."""
    if application.proposal_run_id is None:
        return
    run_id = str(application.proposal_run_id)
    run = session.get(ProposalRunRecord, run_id)
    if run is None:
        raise LookupError("Proposal run not found.")
    patch = application.patch.model_dump(mode="json", by_alias=True)
    if run.context.get("parentRunId"):
        patch.pop("visualCandidateJobId", None)
    if (run.result is None or run.result.get("patch") != patch or run.result.get("ir_digest") != ir_digest
            or run.context.get("projectId") != application.project_id
            or run.context.get("sceneId") != application.scene_id):
        raise PatchConflict("The patch and scene must match the proposal run.")
    status = "committed" if committed_revision_id else "applied"
    # Lock the decision before writing context so a concurrent render link
    # is preserved, including when it was stored after the initial read.
    changed = session.execute(update(ProposalRunRecord).where(
        ProposalRunRecord.id == run_id, ProposalRunRecord.status == "ready_for_review",
    ).values(status=status, updated_at=_now()))
    if changed.rowcount == 1:
        if committed_revision_id:
            session.refresh(run)
            run.context = {**run.context, "committedRevisionId": committed_revision_id}
        return
    session.refresh(run)
    if status == "applied" and run.status == "applied":
        return
    raise PatchConflict("This proposal run is no longer available for review.")


def _transition(run_id: str, status: RunStatus, **fields) -> bool:
    now = _now()
    with session_scope() as session:
        _expire(session, run_id, now)
        changed = session.execute(update(ProposalRunRecord).where(
            ProposalRunRecord.id == run_id, ProposalRunRecord.status.in_(_ACTIVE), ProposalRunRecord.expires_at > now,
        ).values(status=status, updated_at=now, **fields))
        return changed.rowcount == 1


def proposal_checkpoint(phase: ActivePhase) -> None:
    run_id = _run_id.get()
    if run_id and not _transition(run_id, phase):
        raise ConflictError("This proposal run has stopped.")


def pipeline_checkpoint(phase: ActivePhase, state: dict[str, Any]) -> None:
    """Move a pipeline run to ``phase`` and publish its progress; stops the pipeline when the run was stopped."""
    run_id = _run_id.get()
    if run_id is None:
        return
    with session_scope() as session:
        run = session.get(ProposalRunRecord, run_id)
        context = {**run.context, "pipeline": state} if run is not None else None
    if context is None or not _transition(run_id, phase, context=context):
        raise ConflictError("This proposal run has stopped.")


def _read_model_usage(run_id: str) -> tuple[dict, ModelUsage]:
    with session_scope() as session:
        run = session.get(ProposalRunRecord, run_id)
        if run is None:
            raise NotFoundError("Proposal run not found.")
        return run.context, ModelUsage.model_validate(run.context.get("modelUsage", {}))


def model_input_count_required() -> bool:
    run_id = _run_id.get()
    return run_id is not None and _read_model_usage(run_id)[0].get("modelCost") is not None


def reserve_model_call(max_output: int | None, *, repair: bool, minimum: int = 1,
                       input_tokens: int | None = None) -> int | None:
    """Reserve the requested allowance before dispatch, even if usage is lost."""
    run_id = _run_id.get()
    if run_id is None:
        return max_output
    context, usage = _read_model_usage(run_id)
    limit = max_output
    if max_output is not None and usage.output_limit is not None:
        limit = min(max_output, usage.output_limit - usage.output_charged)
        if limit < minimum:
            exhaust_model_budget()
    if cost_data := context.get("modelCost"):
        cost = ModelCost.model_validate(cost_data)
        if input_tokens is None or limit is None:
            raise ServiceUnavailableError("This provider cannot reserve the configured model cost.")
        available = cost.limit_usd - cost.charged_usd - cost.price(input_tokens, 0)
        if available < cost.price(0, minimum):
            exhaust_model_budget("cost")
        if cost.output_usd_per_million:
            limit = min(limit, int(available // cost.price(0, 1)))
        cost.charged_usd += cost.price(input_tokens, limit)
        context = {**context, "modelCost": cost.model_dump(mode="json", by_alias=True)}
    usage.calls += 1
    usage.repair_calls += int(repair)
    usage.output_charged += limit or 0
    if not _transition(run_id, "repairing" if repair else "proposing",
                       context={**context, "modelUsage": usage.model_dump(by_alias=True)}):
        raise ConflictError("This proposal run has stopped.")
    return limit


def record_model_usage(reserved_output: int, input_tokens: object, output_tokens: object, *,
                       reserved_input: int | None = None) -> None:
    run_id = _run_id.get()
    known_input = type(input_tokens) is int and input_tokens >= 0
    known_output = type(output_tokens) is int and output_tokens >= 0
    if run_id is None or not (known_input or known_output):
        return
    context, usage = _read_model_usage(run_id)
    charged_output = output_tokens if known_output else reserved_output
    if known_output:
        usage.output_charged += charged_output - reserved_output
        usage.reported_output_tokens += charged_output
        usage.calls_with_usage += 1
    if known_input:
        usage.reported_input_tokens += input_tokens
    context = {**context, "modelUsage": usage.model_dump(by_alias=True)}
    if (cost_data := context.get("modelCost")) and reserved_input is not None:
        cost = ModelCost.model_validate(cost_data)
        charged_input = input_tokens if known_input else reserved_input
        cost.charged_usd += cost.price(charged_input, charged_output) - cost.price(reserved_input, reserved_output)
        context["modelCost"] = cost.model_dump(mode="json", by_alias=True)
        if charged_input > reserved_input or cost.charged_usd > cost.limit_usd:
            exhaust_model_budget("cost", context=context)
    if usage.output_limit is not None and (charged_output > reserved_output or usage.output_charged > usage.output_limit):
        exhaust_model_budget(context=context)
    if not _transition(run_id, "validating", context=context):
        raise ConflictError("This proposal run has stopped.")


def exhaust_model_budget(kind: Literal["output", "cost"] = "output", **fields) -> None:
    run_id = _run_id.get()
    if run_id is None or not _transition(run_id, "budget_exhausted", failure_status=429, **fields):
        raise ConflictError("This proposal run has stopped.")
    raise QuotaExceededError(f"This proposal used its model {kind} budget.")


def exhaust_model_budget_if_spent(minimum_output: int = 1) -> None:
    run_id = _run_id.get()
    if run_id is None:
        return
    context, usage = _read_model_usage(run_id)
    if usage.output_limit is not None and usage.output_charged >= usage.output_limit:
        exhaust_model_budget()
    if cost_data := context.get("modelCost"):
        cost = ModelCost.model_validate(cost_data)
        if cost.limit_usd - cost.charged_usd < cost.price(0, minimum_output):
            exhaust_model_budget("cost")


def finish_proposal_run(proposal: GraphProposalReview, *, candidate_render_job_id: str | None = None) -> None:
    """Publish the proposal for review. A pipeline's matching preview is linked in the same update, so a client
    never sees a run that is ready for review without its preview."""
    run_id = _run_id.get()
    if run_id is None:
        return
    fields: dict[str, Any] = {"result": proposal.model_dump(mode="json", by_alias=True)}
    if candidate_render_job_id:
        with session_scope() as session:
            run = session.get(ProposalRunRecord, run_id)
            if run is not None:
                fields["context"] = {**run.context, "candidateRenderJobId": candidate_render_job_id}
    if not _transition(run_id, "ready_for_review", **fields):
        raise ConflictError("This proposal run has stopped.")


def _configured_model_cost(provider: str) -> ModelCost | None:
    if provider != "openai" or not get_settings().ai.proposal_cost_limit_usd:
        return None

    def amount(name: str, *, positive: bool = False) -> Decimal:
        try:
            value = Decimal(os.environ.get(name, "").strip())
            if not value.is_finite() or not 0 <= value <= 1_000_000 or (positive and not value):
                raise ValueError
            if value.as_tuple().exponent < -6:
                raise ValueError
        except (InvalidOperation, ValueError) as error:
            raise ServiceUnavailableError(
                f"{name} must be configured as a USD amount with up to six decimal places."
            ) from error
        return value

    return ModelCost(limitUsd=amount("MANIM_STUDIO_PROPOSAL_COST_LIMIT_USD", positive=True),
                     inputUsdPerMillion=amount("MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION"),
                     outputUsdPerMillion=amount("MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION"))


def count_active_runs(mode: str) -> int:
    """Runs of ``mode`` that are queued or working and have not expired."""
    now = _now()
    with session_scope() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(ProposalRunRecord)
                .where(
                    ProposalRunRecord.status.in_(_ACTIVE),
                    ProposalRunRecord.expires_at > now,
                    ProposalRunRecord.context["mode"].as_string() == mode,
                )
            )
            or 0
        )


def create_proposal_run(run_id: str, request: AIProposalRequest, *, mode: str | None = None,
                        timeout_seconds: int | None = None) -> ProposalRun:
    """Persist a run before any work is dispatched, so its ID is known and a retry can find it."""
    _insert_run(run_id, request, mode=mode, timeout_seconds=timeout_seconds)
    run = read_proposal_run(run_id)
    if run is None:
        raise RuntimeError(f"Inserted proposal run {run_id} could not be read back.")
    return run


def fail_proposal_run(run_id: str, failure_status: int) -> None:
    _transition(run_id, "failed", failure_status=failure_status)


@contextmanager
def track_proposal_run(run_id: str | None, request: AIProposalRequest, *, mode: str | None = None,
                       timeout_seconds: int | None = None, create: bool = True):
    """Attach the current work to a run (creating it unless it was created before dispatch) and record failures."""
    if run_id is None:
        yield
        return
    if create:
        _insert_run(run_id, request, mode=mode, timeout_seconds=timeout_seconds)
    token = _run_id.set(run_id)
    try:
        yield
    except Exception as error:
        status = error.status_code if isinstance(error, AppError) else getattr(error, "status_code", 500)
        _transition(run_id, "failed", failure_status=status)
        raise
    finally:
        _run_id.reset(token)


def _insert_run(run_id: str, request: AIProposalRequest, *, mode: str | None, timeout_seconds: int | None) -> None:
    now = _now()
    ai_cfg = get_settings().ai
    timeout = timeout_seconds or int(os.environ.get("MANIM_STUDIO_PROPOSAL_TIMEOUT_SECONDS", "650"))
    if timeout <= 0:
        raise RuntimeError("MANIM_STUDIO_PROPOSAL_TIMEOUT_SECONDS must be positive.")
    provider = ai_cfg.provider
    # Reasoning tokens count as output, so reasoning models get a larger default allowance.
    reasoning = provider == "openai" and model_gateway.reasoning_effort() is not None
    output_limit = int(ai_cfg.proposal_output_tokens_raw or ("60000" if reasoning else "4600"))
    if output_limit <= 0:
        raise RuntimeError("MANIM_STUDIO_PROPOSAL_OUTPUT_TOKENS must be positive.")
    usage = ModelUsage(outputLimit=output_limit if provider in {"openai", "ollama"} else None)
    cost = _configured_model_cost(provider)
    context = {"projectId": request.project_id, "sceneId": request.scene_id, "mode": mode or request.mode,
               "baseRevision": editor_revision(request), "prompt": request.prompt,
               "provider": provider, "modelUsage": usage.model_dump(by_alias=True),
               "model": (model_gateway.active_model() if provider == "openai"
                         else ai_cfg.model or (model_gateway.preferred_model() if provider == "codex" else None))}
    if cost is not None:
        context["modelCost"] = cost.model_dump(mode="json", by_alias=True)
    try:
        with session_scope() as session:
            session.add(ProposalRunRecord(id=run_id, status="created", context=context, created_at=now,
                                          updated_at=now, expires_at=now + timedelta(seconds=timeout)))
    except IntegrityError as error:
        raise ConflictError("This proposal run ID has already been used.") from error
