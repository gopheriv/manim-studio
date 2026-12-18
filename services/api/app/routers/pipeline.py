"""AI animation pipeline runs: one prompt to a reviewed, previewed candidate scene."""
from __future__ import annotations

import contextlib
import hashlib
import logging
import threading
from contextvars import copy_context
from functools import partial
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException

from .. import api_support, model_gateway
from ..ai import GraphGenerationProvider, ProviderUnavailable, configured_provider, llm_is_configured
from ..ai.service import generate_graph_addition, request_local_repair
from ..config import get_settings
from ..graph_patches import GraphProposalReview, InvalidPatch, PatchApplication, PatchConflict, apply_graph_patch, propose_patch
from ..pipeline.orchestrator import Pipeline, PipelineOutcome, PipelineRequest, PipelineTools
from ..process_lock import cache_lock
from ..proposal_runs import (
    ProposalRun,
    count_active_runs,
    create_proposal_run,
    current_proposal_run_id,
    fail_proposal_run,
    finish_proposal_run,
    interrupt_pipeline_run,
    interrupted_pipeline_candidates,
    owned_render_ids,
    pipeline_checkpoint,
    proposal_checkpoint,
    read_proposal_run,
    track_proposal_run,
)
from ..rendering import RenderQueueUnavailable, job_response
from ..retrieval.knowledge import knowledge_index
from ..schemas import GenerateGraphRequest, GraphRequest, RenderJobResponse, ValidationIssue
from ..storage import data_root
from ..visual.repair import VisualRepairRequest, propose_visual_repair
from ..visual.vision_review import VisionReviewRequest, run_review, vision_settings

router = APIRouter()
logger = logging.getLogger(__name__)
# Serializes the "find or create" step of starting a run, so two retries of one start cannot both create it.
_start_lock = threading.Lock()


def _pipeline_lease(run_id: str):
    key = hashlib.sha256(run_id.encode("ascii")).hexdigest()
    return cache_lock(data_root() / "pipeline", key, 0)


def recover_interrupted_runs() -> None:
    """Fail work left behind by another API process before recovering the render queue."""
    held_lease = False
    for run_id in interrupted_pipeline_candidates():
        with _pipeline_lease(run_id) as orphaned:
            if not orphaned:
                held_lease = True
                continue
            interrupt_pipeline_run(run_id)
            run = read_proposal_run(run_id)
            if run is not None and run.status in {"failed", "cancelled", "superseded", "budget_exhausted"}:
                for job_id in owned_render_ids(run):
                    api_support.render_manager.cancel(job_id)
    if held_lease:
        # A dying owner in another process releases its file lock but cannot wake us.
        # Keep the active-work cadence only while a known pipeline lease is held.
        api_support.render_manager.recovery_wakeup.retry_after(1.0)


def pipeline_vision_settings() -> tuple[str, str] | None:
    """Vision for pipeline runs: the configured vision model, else the resolved OpenAI model (it accepts images)."""
    ai_cfg = get_settings().ai
    if not ai_cfg.pipeline_vision:
        return None
    if settings := vision_settings():
        return settings
    provider = ai_cfg.provider
    if provider == "openai" and ai_cfg.openai_api_key:
        return "openai", model_gateway.active_model()
    if provider == "codex":
        # The Codex CLI login can review images too (frames are attached with --image).
        return "codex", ai_cfg.model or model_gateway.preferred_model()
    return None


def build_tools(request: PipelineRequest, provider: GraphGenerationProvider) -> PipelineTools:
    base = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)

    def generate(req: GenerateGraphRequest):
        return generate_graph_addition(req, provider_factory=lambda: provider, index=knowledge_index)

    def local_repair(scene: GraphRequest, issues: list[ValidationIssue], prompt: str) -> tuple[GraphRequest, str]:
        # The user's existing blocks are protected; only pipeline-created blocks can be edited.
        repaired, summary, _evidence = request_local_repair(
            provider, scene, issues, prompt, protected=base, evidence_limit=8, index=knowledge_index
        )
        return repaired, summary

    def render(scene: GraphRequest, compiled, analysis) -> str:
        api_support.require_render_backend()
        try:
            job = api_support.render_manager.create(
                scene.graph,
                scene.timeline,
                scene.scene,
                compiled.code,
                scene_id=request.scene_id,
                revision=compiled.ir_digest,
                scene_name="AI pipeline preview",
                source_map=compiled.source_map,
                ir_digest=compiled.ir_digest,
                compiler=compiled.compiler_version,
                profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                scene_ir=analysis.ir,
                pipeline_run_id=current_proposal_run_id(),
            )
        except RenderQueueUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        return job.id

    def job(job_id: str) -> RenderJobResponse | None:
        found = api_support.render_manager.get(job_id)
        return job_response(found) if found is not None else None

    def visual_repair(scene: GraphRequest, manifest, index: int) -> GraphRequest | None:
        try:
            review = propose_visual_repair(
                VisualRepairRequest(
                    graph=scene.graph,
                    timeline=scene.timeline,
                    scene=scene.scene,
                    projectId=request.project_id,
                    sceneId=request.scene_id,
                    sourceRevision=manifest.revision,
                    findingIndex=index,
                ),
                manifest,
                knowledge_index,
            )
        except (InvalidPatch, PatchConflict, LookupError, ValueError):
            return None
        return GraphRequest(graph=review.graph, timeline=review.timeline, scene=review.scene)

    settings = pipeline_vision_settings()

    def vision(manifest, objective: str):
        return run_review(
            api_support.render_manager.artifact_store,
            manifest,
            VisionReviewRequest(objective=objective),
            settings=settings,
        )

    return PipelineTools(
        provider=provider,
        generate=generate,
        local_repair=local_repair,
        render=render,
        job=job,
        manifest=lambda job_id: api_support.render_manager.manifest(job_id),
        visual_repair=visual_repair,
        vision=vision if settings else None,
        checkpoint=pipeline_checkpoint,
        cancel=api_support.render_manager.cancel,
    )


def _review(request: PipelineRequest, outcome: PipelineOutcome) -> GraphProposalReview:
    proposal_checkpoint("validating")
    try:
        patch = propose_patch(
            request,
            outcome.candidate,
            reason=outcome.summary,
            project_id=request.project_id,
            scene_id=request.scene_id,
            evidence_ids=outcome.evidence_ids,
        )
        review = apply_graph_patch(
            PatchApplication(
                graph=request.graph,
                timeline=request.timeline,
                scene=request.scene,
                projectId=request.project_id,
                sceneId=request.scene_id,
                patch=patch,
            )
        )
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    return GraphProposalReview(
        graph=review.graph,
        timeline=review.timeline,
        scene=review.scene,
        ir_digest=review.ir_digest,
        mathFindings=review.math_findings,
        patch=patch,
        retrievedComponents=outcome.retrieved,
    )


def execute_pipeline(run_id: str, request: PipelineRequest) -> None:
    """Run a pipeline whose run record already exists (created by the start endpoint before dispatch)."""
    from . import ai as ai_routes

    settings = get_settings()
    try:
        with track_proposal_run(run_id, request, mode="pipeline", create=False):
            proposal_checkpoint("storyboarding")
            if settings.ai.provider == "openai":
                model_gateway.resolve_openai_model()
            try:
                provider = ai_routes.configured_provider()
            except ProviderUnavailable as error:
                raise HTTPException(status_code=503, detail=str(error)) from error
            pipeline = Pipeline(
                request,
                build_tools(request, provider),
                repair_rounds=settings.ai.pipeline_repair_rounds,
                render_deadline_seconds=settings.render.candidate_render_seconds + 60,
            )
            try:
                outcome = pipeline.run()
                # Publish the final state (vision results and the last stage log are recorded after the last checkpoint).
                pipeline_checkpoint("validating", outcome.state)
                review = _review(request, outcome)
            except Exception as error:
                detail = error.detail if isinstance(error, HTTPException) else str(error)
                if not (isinstance(error, HTTPException) and error.status_code in {409, 429}):
                    with contextlib.suppress(HTTPException):
                        pipeline_checkpoint(pipeline.state["stage"], {**pipeline.state, "error": str(detail)[:600]})
                raise
            # The preview is linked only when it rendered exactly the scene being proposed.
            attempts = outcome.state.get("preview", {}).get("attempts", [])
            matches = bool(outcome.preview_job_id and attempts and attempts[-1].get("irDigest") == review.ir_digest)
            finish_proposal_run(
                review.model_copy(update={"run_id": UUID(run_id)}),
                candidate_render_job_id=outcome.preview_job_id if matches else None,
            )
    except Exception:  # the run record carries the failure status for the client
        logger.exception("AI pipeline run %s failed", run_id)


@router.post("/api/ai/pipeline-runs", response_model=ProposalRun, status_code=202)
def start_pipeline_run(request: PipelineRequest) -> ProposalRun:
    """Start storyboard -> blocks -> compile -> visual twin -> preview -> vision -> repair; poll the returned run.

    Idempotent per ``runId``: the run is recorded before it is dispatched, so a retried start returns the same run.
    The number of active runs is capped, which also bounds the executor's queue.
    """
    api_support.require_scene_access(request.project_id, request.scene_id)
    if not llm_is_configured():
        raise HTTPException(
            status_code=503,
            detail="Configure an LLM provider (OPENAI_API_KEY, the Codex CLI, or Ollama) to create animations.",
        )
    settings = get_settings()
    run_id = str(request.run_id or uuid4())
    with _start_lock, contextlib.ExitStack() as lease:
        existing = read_proposal_run(run_id)
        if existing is not None:
            if existing.mode != "pipeline":
                raise HTTPException(status_code=409, detail="This run ID belongs to another kind of AI run.")
            return existing
        limit = settings.ai.pipeline_max_active
        if count_active_runs("pipeline") >= limit:
            raise HTTPException(
                status_code=429,
                detail=f"{limit} animations are already being created. Wait for one to finish or stop it, then try again.",
            )
        if not lease.enter_context(_pipeline_lease(run_id)):
            raise HTTPException(status_code=503, detail="This run is being started. Retry with the same run ID.")
        # Another server could have completed this ID after the first lookup and before we acquired its lease.
        existing = read_proposal_run(run_id)
        if existing is not None:
            if existing.mode != "pipeline":
                raise HTTPException(status_code=409, detail="This run ID belongs to another kind of AI run.")
            return existing
        run = create_proposal_run(
            run_id,
            request,
            mode="pipeline",
            timeout_seconds=settings.ai.pipeline_timeout_seconds,
        )
        try:
            run_in_account = partial(copy_context().run, execute_pipeline)
            future = api_support.pipeline_executor.submit(run_in_account, run_id, request)
        except RuntimeError as error:  # the executor is shutting down
            fail_proposal_run(run_id, 503)
            raise HTTPException(status_code=503, detail="The AI pipeline is shutting down. Try again shortly.") from error
        worker_lease = lease.pop_all()
        wakeup = api_support.render_manager.recovery_wakeup

        def release_worker_lease(_future):
            worker_lease.close()
            wakeup.notify()

        future.add_done_callback(release_worker_lease)
        wakeup.notify()  # Only after durable creation, submission, and transferring its lease.
    return run


__all__ = ["configured_provider", "execute_pipeline", "router", "start_pipeline_run"]
