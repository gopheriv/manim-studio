"""Retrieval, explanations, graph generation/repair and tracked AI proposals."""
from __future__ import annotations

import importlib.metadata
import importlib.util
import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException

from .. import api_support
from ..ai import GraphGenerationProvider, ProviderUnavailable, configured_provider
from ..api_support import animation_engine
from ..compiler import compile_analysis
from ..corrective import apply_repair_edits, plan_repair, repair_context, repair_diagnostics
from ..retrieval.embeddings import EmbeddingError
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
from ..retrieval.knowledge import evidence_package, installed_manim_version, knowledge_index
from ..proposal_runs import (
    ProposalRun,
    StopProposalRun,
    finish_proposal_run,
    proposal_checkpoint,
    read_proposal_run,
    reject_proposal_run,
    stop_proposal_run,
    store_candidate_repair,
    track_proposal_run,
)
from ..registry import COMPONENT_BY_ID
from ..rendering import RenderQueueUnavailable, job_response
from ..schemas import (
    AnimationSuggestionResponse,
    ComponentSearchResult,
    ExplainNodeRequest,
    GeneratedGraphAddition,
    GenerateGraphRequest,
    GraphEdge,
    GraphGenerationResponse,
    GraphNode,
    GraphRepairRequest,
    GraphRepairResponse,
    GraphRequest,
    KnowledgeIndexStatus,
    NodeExplanationResponse,
    NodeGraph,
    ReindexRequest,
    RenderJobResponse,
    RenderRequest,
    RepairEdits,
    SearchRequest,
    SuggestAnimationRequest,
    TimelineEvent,
    ValidationIssue,
)
from ..telemetry import record, stage
from ..retrieval.upstream_docs import (
    UpstreamDocsError,
    load_cached_upstream_docs_summary,
    load_upstream_api_records,
    save_upstream_docs_cache,
)
from ..retrieval.vector_store import VectorStoreError
from ..visual.repair import VisualRepairRequest, propose_visual_repair
from .renders import read_render, render_manifest

router = APIRouter()


@router.post("/api/ai/search-components", response_model=list[ComponentSearchResult])
def search(request: SearchRequest) -> list[dict[str, object]]:
    with stage("retrieval", operation="search") as observation:
        matches = knowledge_index.search_components(
            request.query, request.limit, category=request.category, tags=request.tags,
            manim_version=request.manim_version, include_dependencies=request.include_dependencies,
        )
        observation["candidates"] = len(matches)
    return matches


@router.post("/api/ai/suggest-animation", response_model=AnimationSuggestionResponse)
def suggest_animation(request: SuggestAnimationRequest) -> AnimationSuggestionResponse:
    suggestions = knowledge_index.search_components(
        request.prompt, request.limit, execution_behavior="animation", manim_version=request.manim_version,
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
    parameter_issues = [issue for issue in animation_engine.validate(graph, []).issues
                        if issue.code in {"parameter.unknown", "parameter.invalid"}]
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
    source_count = len({(record.source_url, record.source_version) for record in knowledge_index.records})
    indexed_upstream = [record for record in knowledge_index.records if record.id.startswith("manim-manual:")]
    cache_summary = load_cached_upstream_docs_summary(indexed_upstream[0].source_version) if indexed_upstream else None
    try:
        vectors_indexed = knowledge_index.sync_semantic_index()
    except (EmbeddingError, VectorStoreError) as error:
        raise HTTPException(status_code=503, detail=f"Local index reloaded, but semantic indexing failed: {error}") from error
    return KnowledgeIndexStatus(
        records=count, components=len(COMPONENT_BY_ID), sources=source_count,
        semanticEnabled=knowledge_index.semantic_configured, vectorsIndexed=vectors_indexed,
        upstreamVersion=(upstream_result.version if upstream_result else (cache_summary["version"] if cache_summary else None)),
        upstreamPagesDiscovered=(upstream_result.pages_discovered if upstream_result else (cache_summary["pages_discovered"] if cache_summary else 0)),
        upstreamPagesFetched=(upstream_result.pages_fetched if upstream_result else (cache_summary["pages_fetched"] if cache_summary else 0)),
        upstreamPagesFailed=(upstream_result.pages_failed if upstream_result else (cache_summary["pages_failed"] if cache_summary else 0)),
        upstreamPagesSkipped=(upstream_result.pages_skipped if upstream_result else (cache_summary["pages_skipped"] if cache_summary else 0)),
    )


@router.post("/api/ai/generate-graph", response_model=GraphGenerationResponse)
def generate_graph(request: GenerateGraphRequest) -> GraphGenerationResponse:
    existing_components = tuple(dict.fromkeys(node.component_id for node in request.graph.nodes))
    proposal_checkpoint("retrieving")
    with stage("retrieval", operation="generation") as observation:
        matched = knowledge_index.generation_candidates(request.prompt, existing_components)
        observation["candidates"] = len(matched)
    if not matched:
        raise HTTPException(status_code=422, detail="The component registry found no relevant blocks for this request.")

    candidate_ids = {result["component"]["id"] for result in matched}
    candidate_defs = [{**result["component"], "dependencies": result["dependencies"]} for result in matched]
    # Reserve evidence slots for a single corrective attempt. Both stages fit
    # in the saved proposal's provenance budget.
    retrieval_evidence = evidence_package(matched, limit=16)

    proposal_checkpoint("proposing")
    try:
        with stage("model_generation", operation="generation"):
            provider = configured_provider()
            proposal_checkpoint("proposing")
            addition = provider.generate(request.prompt, candidate_defs, request.graph, request.timeline, retrieval_evidence)
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    proposal_checkpoint("validating")
    record("generation_draft", nodes=len(addition.nodes),
           unregistered_nodes=sum(node.component_id not in COMPONENT_BY_ID for node in addition.nodes),
           unretrieved_nodes=sum(node.component_id not in candidate_ids for node in addition.nodes))
    existing_ids = {node.id for node in request.graph.nodes}
    if len({node.id for node in addition.nodes}) != len(addition.nodes):
        raise HTTPException(status_code=422, detail="The model returned duplicate node IDs. Request the proposal again.")
    addition = _rekey_colliding_nodes(addition, existing_ids)
    generated_ids = {node.id for node in addition.nodes}

    new_nodes: list[GraphNode] = []
    issues: list[ValidationIssue] = []
    rightmost = max((node.position.x for node in request.graph.nodes), default=120)
    start_x = rightmost + 250
    for index, generated in enumerate(addition.nodes):
        if generated.component_id not in candidate_ids:
            issues.append(ValidationIssue(code="generation.component_not_retrieved", nodeId=generated.id,
                                          message=f"Generated component '{generated.component_id}' was not retrieved for this request."))
        parameters: dict[str, object] = {}
        for parameter in generated.parameters:
            if parameter.name in parameters:
                raise HTTPException(status_code=422, detail=f"Generated node '{generated.id}' repeats parameter '{parameter.name}'.")
            parameters[parameter.name] = parameter.value
        new_nodes.append(GraphNode.model_validate({
            "id": generated.id,
            "componentId": generated.component_id,
            "parameters": parameters,
            "position": {"x": start_x + (index % 2) * 235, "y": 90 + (index // 2) * 150},
        }))

    existing_end = max((event.start + event.duration for event in request.timeline), default=0)
    simultaneous_requested = any(term in request.prompt.casefold() for term in ("simultaneous", "at the same time", "in parallel", "concurrently"))
    existing_starts = {event.start for event in request.timeline}
    for event in addition.timeline:
        if event.node_id not in generated_ids:
            raise HTTPException(status_code=422, detail=f"Timeline event references generated node '{event.node_id}' which does not exist.")
        if event.start < existing_end and not (simultaneous_requested and event.start in existing_starts):
            raise HTTPException(status_code=422, detail="Generated events must start after the existing timeline so current events remain unchanged.")

    all_node_ids = existing_ids | generated_ids
    for edge in addition.edges:
        if edge.source not in all_node_ids or edge.target not in all_node_ids:
            raise HTTPException(status_code=422, detail="Generated connections must reference existing or newly generated node IDs.")

    if len(all_node_ids) > 300 or len(request.graph.edges) + len(addition.edges) > 600 or len(request.timeline) + len(addition.timeline) > 300:
        raise HTTPException(status_code=422, detail="The generated addition exceeds the scene size limits.")

    graph = NodeGraph.model_validate({
        "schemaVersion": request.graph.schema_version,
        "nodes": [node.model_dump(by_alias=True) for node in request.graph.nodes + new_nodes],
        "edges": [edge.model_dump(by_alias=True) for edge in request.graph.edges] + [
            GraphEdge.model_validate({**edge.model_dump(by_alias=True), "id": str(uuid4())}).model_dump(by_alias=True)
            for edge in addition.edges
        ],
    })
    timeline = request.timeline + [
        TimelineEvent.model_validate({
            "id": str(uuid4()),
            "nodeId": event.node_id,
            "start": event.start,
            "duration": event.duration,
            "easing": event.easing,
        }) for event in addition.timeline
    ]
    draft = GraphRequest(graph=graph, timeline=timeline, scene=request.scene)
    base = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
    if not issues:
        issues = animation_engine.compile(graph, timeline, request.scene).issues
    repair_evidence = []
    summary = addition.summary
    if issues:
        try:
            draft, summary, repair_evidence = _request_local_repair(
                provider, draft, issues, request.prompt, protected=base, evidence_limit=8,
            )
            # Repairs must obey the same append-only generation timing rule.
            base_event_ids = {event.id for event in base.timeline}
            if any(event.id not in base_event_ids and event.start < existing_end
                   and not (simultaneous_requested and event.start in existing_starts) for event in draft.timeline):
                raise InvalidPatch("The repaired animation would change the existing timeline schedule.")
        except ProviderUnavailable as error:
            raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in issues]) from error
        except InvalidPatch as error:
            diagnostics = list(dict.fromkeys(issue.model_dump_json(by_alias=True) for issue in [*issues, *error.issues]))
            raise HTTPException(status_code=422, detail=[json.loads(item) for item in diagnostics]) from error
    evidence_ids = list(dict.fromkeys(item["recordId"] for item in [*retrieval_evidence, *repair_evidence]))
    return GraphGenerationResponse(graph=draft.graph, timeline=draft.timeline, summary=summary,
                                   retrievedComponents=matched, evidenceIds=evidence_ids, repairEvidence=repair_evidence)


def _rekey_colliding_nodes(addition: GeneratedGraphAddition, existing_ids: set[str]) -> GeneratedGraphAddition:
    """Give generated nodes that reuse an existing node ID a fresh ID.

    Models often reuse natural IDs such as ``circle`` when the scene already has
    one. Generation is append-only, so a reused ID names the new node: its edges
    and timeline events follow the rename and existing nodes stay untouched.
    """
    taken = existing_ids | {node.id for node in addition.nodes}
    renamed: dict[str, str] = {}
    for node in addition.nodes:
        if node.id not in existing_ids:
            continue
        suffix = 2
        while (candidate := f"{node.id[:76]}-{suffix}") in taken:
            suffix += 1
        renamed[node.id] = candidate
        taken.add(candidate)
    if not renamed:
        return addition
    return addition.model_copy(update={
        "nodes": [node.model_copy(update={"id": renamed.get(node.id, node.id)}) for node in addition.nodes],
        "edges": [edge.model_copy(update={"source": renamed.get(edge.source, edge.source),
                                          "target": renamed.get(edge.target, edge.target)}) for edge in addition.edges],
        "timeline": [event.model_copy(update={"node_id": renamed.get(event.node_id, event.node_id)})
                     for event in addition.timeline],
    })


def _request_local_repair(provider: GraphGenerationProvider, scene: GraphRequest, issues: list[ValidationIssue],
                          prompt: str, *, protected: GraphRequest | None = None,
                          evidence_limit: int = 24) -> tuple[GraphRequest, str, list[dict]]:
    proposal_checkpoint("repairing")
    with stage("retrieval", operation="repair") as observation:
        plan = plan_repair(knowledge_index, scene, issues, prompt, protected=protected, evidence_limit=evidence_limit)
        observation["candidates"] = len(plan.candidates)
    repair = getattr(provider, "repair", None)
    if not callable(repair):
        raise ProviderUnavailable("The configured LLM provider does not support targeted repairs.")
    graph, timeline = repair_context(scene, plan)
    scope = {**plan.scope(), "timelineEnd": max((event.start + event.duration for event in scene.timeline), default=0)}
    proposal_checkpoint("repairing")
    with stage("model_generation", operation="repair"):
        edits = repair(prompt, plan.candidates, graph, timeline, plan.issues, plan.evidence, scope)
    proposal_checkpoint("validating")
    if not isinstance(edits, RepairEdits):
        raise InvalidPatch("The provider did not return a valid repair edit list.")
    candidate = apply_repair_edits(scene, plan, edits)
    repaired_nodes = {node.id: node.component_id for node in candidate.graph.nodes}
    if any(repaired_nodes.get(node_id) not in choices for node_id, choices in plan.replacements.items()):
        raise InvalidPatch("The repair left a diagnosed unsupported component in the scene.", issues)
    compiled = animation_engine.compile(candidate.graph, candidate.timeline, candidate.scene)
    if not compiled.valid:
        raise InvalidPatch("The local repair still has compiler errors.", compiled.issues)
    return candidate, edits.summary, plan.evidence


@router.post("/api/ai/repair-graph", response_model=GraphRepairResponse)
def repair_graph(request: GraphRepairRequest) -> GraphRepairResponse:
    prompt = request.prompt.strip() or "Repair the current graph while preserving its intended animation."
    proposal_checkpoint("validating")
    compiled = animation_engine.compile(request.graph, request.timeline, request.scene)
    issues = repair_diagnostics(compiled, request.issues)
    if not issues:
        raise HTTPException(status_code=422, detail="The current scene has no compiler or source-mapped runtime diagnostic to repair.")
    try:
        candidate, summary, evidence = _request_local_repair(configured_provider(), request, issues, prompt)
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    return GraphRepairResponse(graph=candidate.graph, timeline=candidate.timeline, summary=summary,
                               evidenceIds=[item["recordId"] for item in evidence], evidence=evidence)


@router.post("/api/ai/proposals", response_model=GraphProposalReview)
def ai_proposal(request: AIProposalRequest,
                run_id: Annotated[UUID | None, Header(alias="X-Proposal-Run-ID")] = None) -> GraphProposalReview:
    with track_proposal_run(str(run_id) if run_id else None, request):
        review = _build_ai_proposal(request)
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
    if run.status == request.status and run.candidate_render_job_id:
        api_support.render_manager.cancel(run.candidate_render_job_id)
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
        return read_render(run.candidate_render_job_id)
    if importlib.util.find_spec("manim") is None:
        raise HTTPException(status_code=503, detail="ManimCE is not installed in the API environment")
    proposal = run.proposal
    analysis = migrate_editor_scene(proposal.graph, proposal.timeline, proposal.scene,
                                    project_id=run.project_id, scene_id=run.scene_id)
    compiled = compile_analysis(analysis)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    if compiled.ir_digest != proposal.ir_digest:
        raise HTTPException(status_code=409, detail="The compiled candidate no longer matches the reviewed proposal.")
    request = RenderRequest(graph=proposal.graph, timeline=proposal.timeline, scene=proposal.scene,
                            sceneId=run.scene_id, revision=proposal.ir_digest, sceneName="AI proposal candidate")
    try:
        job = api_support.render_manager.create(request.graph, request.timeline, request.scene, compiled.code,
                                    scene_id=request.scene_id, revision=request.revision, scene_name=request.scene_name,
                                    source_map=compiled.source_map, ir_digest=compiled.ir_digest,
                                    compiler=compiled.compiler_version,
                                    profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                                    scene_ir=analysis.ir, proposal_run_id=str(run_id))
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
        base = PatchApplication(graph=request.graph, timeline=request.timeline, scene=request.scene,
                                projectId=request.project_id, sceneId=request.scene_id, patch=original.patch)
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
        manifest = render_manifest(run.candidate_render_job_id)
        # Earlier tracked renders used a detached job record without copying
        # the compiled project scope to their manifest. The stored run owns it.
        if manifest.project_id is None and manifest.identity.ir_digest == original.ir_digest:
            manifest = manifest.model_copy(update={"project_id": run.project_id})
        repair = propose_visual_repair(VisualRepairRequest(
            graph=original.graph, timeline=original.timeline, scene=original.scene, projectId=request.project_id,
            sceneId=request.scene_id, sourceRevision=original.ir_digest, findingIndex=request.finding_index,
        ), manifest, knowledge_index)
        patch = propose_patch(base, repair, reason=f"{original.patch.reason[:1500]} {repair.patch.reason}",
                              project_id=request.project_id, scene_id=request.scene_id,
                              evidence_ids=list(dict.fromkeys([*repair.patch.evidence_ids, *original.patch.evidence_ids]))[:24])
        result = apply_graph_patch(base.model_copy(update={"patch": patch}))
        source = repair.visual_repair
        assert source is not None
        if result.ir_digest != repair.ir_digest:
            raise InvalidPatch("The repaired patch does not reproduce the validated candidate.")
        proposal = GraphProposalReview(**result.model_dump(by_alias=True), patch=patch,
                                       retrievedComponents=original.retrieved_components,
                                       repairEvidence=repair.repair_evidence,
                                       visualRepair=source.model_copy(update={"candidate_ir_digest": result.ir_digest}))
        return store_candidate_repair(run, proposal)
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _build_ai_proposal(request: AIProposalRequest) -> GraphProposalReview:
    retrieved = []
    evidence_ids = []
    if request.mode == "generate":
        if len(request.prompt.strip()) < 5:
            raise HTTPException(status_code=422, detail="Describe the animation in at least five characters.")
        result = generate_graph(GenerateGraphRequest(prompt=request.prompt, graph=request.graph, timeline=request.timeline,
                                                     scene=request.scene))
        retrieved = result.retrieved_components
        evidence_ids = result.evidence_ids
        repair_evidence = result.repair_evidence
    else:
        result = repair_graph(GraphRepairRequest(prompt=request.prompt, graph=request.graph, timeline=request.timeline,
                                                 scene=request.scene, issues=request.issues))
        evidence_ids = result.evidence_ids
        repair_evidence = result.evidence
    candidate = GraphRequest(graph=result.graph, timeline=result.timeline, scene=request.scene)
    proposal_checkpoint("validating")
    try:
        with stage("patch_validation"):
            patch = propose_patch(request, candidate, reason=result.summary, project_id=request.project_id,
                                  scene_id=request.scene_id, evidence_ids=evidence_ids)
            review = apply_graph_patch(PatchApplication(
                graph=request.graph, timeline=request.timeline, scene=request.scene,
                projectId=request.project_id, sceneId=request.scene_id, patch=patch,
            ))
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return GraphProposalReview(graph=review.graph, timeline=review.timeline, scene=review.scene,
                               ir_digest=review.ir_digest, mathFindings=review.math_findings,
                               patch=patch, retrievedComponents=retrieved, repairEvidence=repair_evidence)
