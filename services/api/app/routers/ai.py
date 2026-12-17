"""Retrieval, explanations, graph generation/repair and tracked AI proposals."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException

from .. import api_support
from ..account_context import hosted_mode
from ..ai import ProviderUnavailable, configured_provider
from ..ai.service import (
    build_ai_proposal,
    generate_graph_addition,
    rekey_colliding_nodes,
    repair_graph_scene,
    request_local_repair,
)
from ..api_support import animation_engine
from ..compiler import compile_analysis
from ..graph_patches import (
    AIProposalRequest,
    GraphProposalReview,
    InvalidPatch,
    PatchApplication,
    PatchConflict,
    apply_graph_patch,
    propose_patch,
)
from ..ir import migrate_editor_scene
from ..proposal_runs import (
    ProposalRun,
    StopProposalRun,
    finish_proposal_run,
    owned_render_ids,
    read_proposal_run,
    reject_proposal_run,
    stop_proposal_run,
    store_candidate_repair,
    track_proposal_run,
)
from ..registry import COMPONENT_BY_ID
from ..rendering import RenderQueueUnavailable, job_response
from ..retrieval.embeddings import EmbeddingError
from ..retrieval.knowledge import installed_manim_version, knowledge_index
from ..retrieval.upstream_docs import (
    UpstreamDocsError,
    load_cached_upstream_docs_summary,
    load_upstream_api_records,
    save_upstream_docs_cache,
)
from ..retrieval.vector_store import VectorStoreError
from ..schemas import (
    AnimationSuggestionResponse,
    ComponentSearchResult,
    ExplainNodeRequest,
    GenerateGraphRequest,
    GraphGenerationResponse,
    GraphRepairRequest,
    GraphRepairResponse,
    KnowledgeIndexStatus,
    NodeExplanationResponse,
    NodeGraph,
    ReindexRequest,
    RenderJobResponse,
    RenderRequest,
    SearchRequest,
    SuggestAnimationRequest,
)
from ..telemetry import record, stage
from ..visual.repair import VisualRepairRequest, propose_visual_repair

router = APIRouter()

# Keep compatibility aliases for tests or helpers referencing private helpers.
_rekey_colliding_nodes = rekey_colliding_nodes
_request_local_repair = request_local_repair


def _require_render_manifest(job_id: str):
    manifest = api_support.render_manager.manifest(job_id)
    if manifest is None:
        if api_support.render_manager.get(job_id) is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        raise HTTPException(status_code=409, detail="This job has no completed artifact manifest")
    return manifest


def _read_render_status(job_id: str) -> RenderJobResponse:
    job = api_support.render_manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    response = job_response(job)
    if job.status == "queued" and not job.message:
        ahead = api_support.render_manager.queued_ahead(job.id)
        if ahead is not None:
            response = response.model_copy(
                update={
                    "message": "Next in line for the render worker."
                    if ahead == 0
                    else f"Waiting for the render worker: {ahead} render{'s' if ahead != 1 else ''} ahead of yours."
                }
            )
    return response


@router.post("/api/ai/search-components", response_model=list[ComponentSearchResult])
def search(request: SearchRequest) -> list[dict[str, object]]:
    with stage("retrieval", operation="search") as observation:
        matches = knowledge_index.search_components(
            request.query,
            request.limit,
            category=request.category,
            tags=request.tags,
            manim_version=request.manim_version,
            include_dependencies=request.include_dependencies,
        )
        observation["candidates"] = len(matches)
    return matches


@router.post("/api/ai/suggest-animation", response_model=AnimationSuggestionResponse)
def suggest_animation(request: SuggestAnimationRequest) -> AnimationSuggestionResponse:
    suggestions = knowledge_index.search_components(
        request.prompt,
        request.limit,
        execution_behavior="animation",
        manim_version=request.manim_version,
    )
    return AnimationSuggestionResponse(suggestions=suggestions)


@router.post("/api/ai/explain-node", response_model=NodeExplanationResponse)
def explain_node(request: ExplainNodeRequest) -> NodeExplanationResponse:
    component = COMPONENT_BY_ID.get(request.component_id)
    if component is None:
        raise HTTPException(status_code=404, detail="Component not found")
    graph = NodeGraph.model_validate({"nodes": [{
        "id": "explain-node", "componentId": request.component_id, "parameters": request.parameters,
    }]})
    parameter_issues = [
        issue for issue in animation_engine.validate(graph, []).issues
        if issue.code in {"parameter.unknown", "parameter.invalid"}
    ]
    if parameter_issues:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in parameter_issues])
    resolved_parameters = {name: spec["default"] for name, spec in component["parameters"].items()}
    resolved_parameters.update(request.parameters)
    query = " ".join((component["name"], component["description"], *component["tags"], request.question)).strip()
    matches = knowledge_index.search_components(query, limit=12)
    component_match = next((match for match in matches if match["component"]["id"] == request.component_id), None)
    evidence = component_match["evidence"] if component_match else []
    try:
        provider = configured_provider()
        explain = getattr(provider, "explain_node", None)
        if not callable(explain):
            raise ProviderUnavailable("The configured LLM provider does not support node explanations.")
        content = explain(component, resolved_parameters, request.question, evidence[:6])
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return NodeExplanationResponse(
        componentId=request.component_id,
        explanation=content.explanation,
        parameterNotes=content.parameter_notes,
        caveats=content.caveats,
        evidence=evidence[:6],
    )


@router.post("/api/ai/reindex", response_model=KnowledgeIndexStatus)
def reindex_knowledge(request: ReindexRequest | None = None) -> KnowledgeIndexStatus:
    if hosted_mode():
        raise HTTPException(status_code=403, detail="The hosted knowledge index is managed by the operator.")
    upstream_result = None
    if request is not None and request.include_upstream:
        version = installed_manim_version() or "0.21.0"
        try:
            upstream_result = load_upstream_api_records(version, max_pages=request.max_pages)
            if not upstream_result.records:
                raise UpstreamDocsError("The crawl returned no parsable API pages; the previous cache was preserved.")
            save_upstream_docs_cache(upstream_result)
        except (UpstreamDocsError, OSError, ValueError) as error:
            raise HTTPException(status_code=502, detail=f"Official Manim documentation ingestion failed: {error}") from error
    count = knowledge_index.reload()
    source_count = len({(rec.source_url, rec.source_version) for rec in knowledge_index.records})
    indexed_upstream = [rec for rec in knowledge_index.records if rec.id.startswith("manim-manual:")]
    cache_summary = load_cached_upstream_docs_summary(indexed_upstream[0].source_version) if indexed_upstream else None
    try:
        vectors_indexed = knowledge_index.sync_semantic_index()
    except (EmbeddingError, VectorStoreError) as error:
        raise HTTPException(status_code=503, detail=f"Local index reloaded, but semantic indexing failed: {error}") from error
    return KnowledgeIndexStatus(
        records=count,
        components=len(COMPONENT_BY_ID),
        sources=source_count,
        semanticEnabled=knowledge_index.semantic_configured,
        vectorsIndexed=vectors_indexed,
        upstreamVersion=(upstream_result.version if upstream_result else (cache_summary["version"] if cache_summary else None)),
        upstreamPagesDiscovered=(upstream_result.pages_discovered if upstream_result else (cache_summary["pages_discovered"] if cache_summary else 0)),
        upstreamPagesFetched=(upstream_result.pages_fetched if upstream_result else (cache_summary["pages_fetched"] if cache_summary else 0)),
        upstreamPagesFailed=(upstream_result.pages_failed if upstream_result else (cache_summary["pages_failed"] if cache_summary else 0)),
        upstreamPagesSkipped=(upstream_result.pages_skipped if upstream_result else (cache_summary["pages_skipped"] if cache_summary else 0)),
    )


@router.post("/api/ai/generate-graph", response_model=GraphGenerationResponse)
def generate_graph(request: GenerateGraphRequest) -> GraphGenerationResponse:
    return generate_graph_addition(request, provider_factory=configured_provider, index=knowledge_index)


@router.post("/api/ai/repair-graph", response_model=GraphRepairResponse)
def repair_graph(request: GraphRepairRequest) -> GraphRepairResponse:
    return repair_graph_scene(request, provider_factory=configured_provider, index=knowledge_index)


@router.post("/api/ai/proposals", response_model=GraphProposalReview)
def ai_proposal(
    request: AIProposalRequest,
    run_id: Annotated[UUID | None, Header(alias="X-Proposal-Run-ID")] = None,
) -> GraphProposalReview:
    api_support.require_scene_access(request.project_id, request.scene_id)
    with track_proposal_run(str(run_id) if run_id else None, request):
        review = build_ai_proposal(request, provider_factory=configured_provider, index=knowledge_index)
        if run_id is not None:
            review = review.model_copy(update={"run_id": run_id})
        finish_proposal_run(review)
        return review


@router.get("/api/ai/proposal-runs/{run_id}", response_model=ProposalRun)
def proposal_run_status(run_id: UUID) -> ProposalRun:
    run = read_proposal_run(str(run_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Proposal run not found.")
    if run.candidate_render_job_id:
        job = api_support.render_manager.get(run.candidate_render_job_id)
        if job is not None:
            run.candidate_render = job_response(job)
    return run


@router.post("/api/ai/proposal-runs/{run_id}/stop", response_model=ProposalRun)
def stop_ai_proposal(run_id: UUID, request: StopProposalRun) -> ProposalRun:
    run = stop_proposal_run(str(run_id), request.status)
    if run.status == request.status:
        # Every render the run created (a pipeline's previews and its candidate), whether queued or running.
        for job_id in owned_render_ids(run):
            api_support.render_manager.cancel(job_id)
    return run


@router.post("/api/ai/proposal-runs/{run_id}/reject", response_model=ProposalRun)
def reject_ai_proposal(run_id: UUID) -> ProposalRun:
    try:
        run = reject_proposal_run(str(run_id))
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if run.candidate_render_job_id:
        api_support.render_manager.cancel(run.candidate_render_job_id)
    return run


@router.post("/api/ai/proposal-runs/{run_id}/render", response_model=RenderJobResponse, status_code=202)
def render_proposal_candidate(run_id: UUID) -> RenderJobResponse:
    run = proposal_run_status(run_id)
    if run.status != "ready_for_review" or run.proposal is None:
        raise HTTPException(status_code=409, detail="This proposal run is no longer available for review.")
    if run.candidate_render_job_id:
        return _read_render_status(run.candidate_render_job_id)
    api_support.require_render_backend()
    proposal = run.proposal
    analysis = migrate_editor_scene(
        proposal.graph, proposal.timeline, proposal.scene, project_id=run.project_id, scene_id=run.scene_id
    )
    compiled = compile_analysis(analysis)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    if compiled.ir_digest != proposal.ir_digest:
        raise HTTPException(status_code=409, detail="The compiled candidate no longer matches the reviewed proposal.")
    request = RenderRequest(
        graph=proposal.graph,
        timeline=proposal.timeline,
        scene=proposal.scene,
        sceneId=run.scene_id,
        revision=proposal.ir_digest,
        sceneName="AI proposal candidate",
    )
    try:
        job = api_support.render_manager.create(
            request.graph,
            request.timeline,
            request.scene,
            compiled.code,
            scene_id=request.scene_id,
            revision=request.revision,
            scene_name=request.scene_name,
            source_map=compiled.source_map,
            ir_digest=compiled.ir_digest,
            compiler=compiled.compiler_version,
            profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
            scene_ir=analysis.ir,
            proposal_run_id=str(run_id),
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PatchConflict as error:
        latest = proposal_run_status(run_id)
        if latest.status == "ready_for_review" and latest.candidate_render is not None:
            return latest.candidate_render
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RenderQueueUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    record("render_link", job_id=job.id)
    return job_response(job)


@router.post("/api/ai/proposal-runs/{run_id}/repair-candidate", response_model=GraphProposalReview)
def repair_proposal_candidate(run_id: UUID, request: VisualRepairRequest) -> GraphProposalReview:
    run = proposal_run_status(run_id)
    original = run.proposal
    if original is None or run.parent_run_id or not run.candidate_render_job_id:
        raise HTTPException(status_code=409, detail="This proposal has no candidate available for a visual repair.")
    try:
        base = PatchApplication(
            graph=request.graph,
            timeline=request.timeline,
            scene=request.scene,
            projectId=request.project_id,
            sceneId=request.scene_id,
            patch=original.patch,
        )
        apply_graph_patch(base)
        if request.source_revision != original.ir_digest:
            raise PatchConflict("The reviewed candidate or its base scene changed.")
        if run.repair_run_id:
            existing = read_proposal_run(run.repair_run_id)
            if existing and existing.status == "ready_for_review" and existing.proposal:
                source = existing.proposal.visual_repair
                if source and f"render:{source.job_id}:visual:{request.finding_index}" in existing.proposal.patch.evidence_ids:
                    return existing.proposal
            raise PatchConflict("This proposal already has a repair review.")
        if run.status != "ready_for_review":
            raise PatchConflict("The reviewed candidate or its base scene changed.")
        manifest = _require_render_manifest(run.candidate_render_job_id)
        if manifest.project_id is None and manifest.identity.ir_digest == original.ir_digest:
            manifest = manifest.model_copy(update={"project_id": run.project_id})
        repair = propose_visual_repair(
            VisualRepairRequest(
                graph=original.graph,
                timeline=original.timeline,
                scene=original.scene,
                projectId=request.project_id,
                sceneId=request.scene_id,
                sourceRevision=original.ir_digest,
                findingIndex=request.finding_index,
            ),
            manifest,
            knowledge_index,
        )
        patch = propose_patch(
            base,
            repair,
            reason=f"{original.patch.reason[:1500]} {repair.patch.reason}",
            project_id=request.project_id,
            scene_id=request.scene_id,
            evidence_ids=list(dict.fromkeys([*repair.patch.evidence_ids, *original.patch.evidence_ids]))[:24],
        )
        result = apply_graph_patch(base.model_copy(update={"patch": patch}))
        source = repair.visual_repair
        if source is None:
            raise InvalidPatch("Visual repair metadata is missing.")
        if result.ir_digest != repair.ir_digest:
            raise InvalidPatch("The repaired patch does not reproduce the validated candidate.")
        proposal = GraphProposalReview(
            **result.model_dump(by_alias=True),
            patch=patch,
            retrievedComponents=original.retrieved_components,
            repairEvidence=repair.repair_evidence,
            visualRepair=source.model_copy(update={"candidate_ir_digest": result.ir_digest}),
        )
        return store_candidate_repair(run, proposal)
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
