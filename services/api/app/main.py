from __future__ import annotations

import asyncio
import importlib.metadata
import importlib.util
import json
import mimetypes
import os
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4
from urllib.parse import quote, unquote, urlsplit

from fastapi import FastAPI, File, Header, HTTPException, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from .ai import GraphGenerationProvider, ProviderUnavailable, configured_provider, llm_is_configured
from .bundled_examples import examples_directory
from .compiler import compile_analysis, compile_ir
from .corrective import apply_repair_edits, plan_repair, repair_context, repair_diagnostics
from .db import database_is_ready, session_scope
from .embeddings import EmbeddingError
from .engine import get_engine
from .graph_patches import (AIProposalRequest, CommittedScenePatch, CommitScenePatch, GraphPatchResult,
                            GraphProposalReview, InvalidPatch, PatchApplication, PatchConflict,
                            ScenePatchRevision, apply_graph_patch, propose_patch)
from .ir import AnimationSceneIR, IRMigrationRequest, IRMigrationResponse, migrate_editor_scene
from .knowledge import evidence_package, installed_manim_version, knowledge_index
from .registry import COMPONENT_BY_ID, list_components
from .scene_evaluator import EvaluatedScene, evaluate_scene
from .hosted_controls import HostedControls
from .telemetry import RequestTelemetry, record, stage
from .proposal_runs import (ProposalRun, StopProposalRun, finish_proposal_run, proposal_checkpoint,
                            read_proposal_run, record_proposal_approval, reject_proposal_run, stop_proposal_run,
                            store_candidate_repair, track_proposal_run)
from .rendering import (PreviewRenderFailed, RenderManager, RenderQueueUnavailable, RenderSubmission,
                        RenderSubmissionConflict, job_response)
from .render_identity import ArtifactManifest
from .visual_repair import VisualRepairRequest, propose_visual_repair, verify_candidate_manifest, verify_visual_patch
from .vision_review import (VisionArtifactUnavailable, VisionReview, VisionReviewConflict, VisionReviewRequest,
                            VisionReviewState, review_state, run_review)
from .schemas import (
    CompileResult,
    ComponentSearchResult,
    AnimationSuggestionResponse,
    CreateSceneRequest,
    ExplainNodeRequest,
    GeneratedGraphAddition,
    GraphRequest,
    GraphGenerationResponse,
    GraphRepairRequest,
    GraphRepairResponse,
    GenerateGraphRequest,
    GraphEdge,
    GraphNode,
    KnowledgeIndexStatus,
    ReindexRequest,
    NodeGraph,
    NodeExplanationResponse,
    ProjectDocument,
    ProjectAsset,
    SceneCompileRequest,
    SceneConfig,
    PreviewFrameRequest,
    RepairEdits,
    RenderJobResponse,
    RenderRequest,
    SceneDocument,
    SearchRequest,
    SuggestAnimationRequest,
    SavedComponentCreate,
    SavedComponentDocument,
    SavedComponentSummary,
    TimelineEvent,
    ValidationResult,
    ValidationIssue,
)
from .vector_store import VectorStoreError
from .upstream_docs import (
    UpstreamDocsError,
    load_cached_upstream_docs_summary,
    load_upstream_api_records,
    save_upstream_docs_cache,
)
from .storage import commit_scene_patch, data_root, delete_project, get_project, list_projects, list_scene_patch_revisions, save_project
from .saved_components import delete_component as delete_saved_component
from .saved_components import get_component as get_saved_component
from .saved_components import list_components as list_saved_components
from .saved_components import save_component as persist_saved_component

render_manager = RenderManager()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop = threading.Event()
    recovery = asyncio.create_task(asyncio.to_thread(render_manager.recover_until_stopped, stop))
    try:
        yield
    finally:
        stop.set()
        await recovery


app = FastAPI(
    title="Manim Studio API",
    version="0.1.0",
    description="Validated graph compilation and local ManimCE rendering for Manim Studio.",
    lifespan=lifespan,
)
# Inside telemetry so rejections keep a request ID, and inside CORS so browsers can read them.
app.add_middleware(HostedControls)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RequestTelemetry)
animation_engine = get_engine()


def _readable_size(size_bytes: int) -> str:
    for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if size_bytes >= scale:
            return f"{size_bytes / scale:.3g} {unit}"
    return f"{size_bytes} bytes"


def _project_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Project not found") from error


def _render_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Render job not found") from error


def _scene_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Scene not found") from error


def _asset_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Asset not found") from error


def _saved_component_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Saved component not found") from error


def _asset_location_is_owned(location: str, project_id: str, asset_id: str) -> bool:
    if location.startswith("s3://"):
        parsed = urlsplit(location)
        key_parts = unquote(parsed.path.lstrip("/")).split("/")
        return parsed.scheme == "s3" and len(key_parts) >= 5 and key_parts[-5:-1] == ["projects", project_id, "assets", asset_id]
    path = render_manager.artifact_store.local_path(location)
    if path is None:
        return False
    expected_root = (data_root() / "projects" / project_id / "assets" / asset_id).resolve()
    return path.is_relative_to(expected_root) and path != expected_root


@app.get("/api/health")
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


@app.get("/api/components")
def components(category: str | None = None) -> list[dict[str, object]]:
    return list_components(category)


@app.get("/api/examples", response_model=list[ProjectDocument])
def examples() -> list[ProjectDocument]:
    examples_root = examples_directory()
    if examples_root is None:
        raise HTTPException(status_code=503, detail="Bundled examples are unavailable.")
    try:
        return [
            ProjectDocument.model_validate(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(examples_root.glob("*.json"))
        ]
    except (OSError, json.JSONDecodeError, ValueError) as error:
        raise HTTPException(status_code=503, detail=f"Could not load bundled examples: {error}") from error


@app.get("/api/components/{component_id}")
def component(component_id: str) -> dict[str, object]:
    result = COMPONENT_BY_ID.get(component_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Component not found")
    return result


@app.get("/api/library/components", response_model=list[SavedComponentSummary])
def saved_components() -> list[SavedComponentDocument]:
    return list_saved_components()


@app.post("/api/library/components", response_model=SavedComponentDocument, status_code=status.HTTP_201_CREATED)
def create_saved_component(request: SavedComponentCreate) -> SavedComponentDocument:
    issues = animation_engine.validate(request.graph, request.timeline).issues
    if issues:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in issues])
    component = persist_saved_component(request)
    knowledge_index.reload()
    return component


@app.get("/api/library/components/{component_id}", response_model=SavedComponentDocument)
def read_saved_component(component_id: str) -> SavedComponentDocument:
    component = get_saved_component(_saved_component_id(component_id))
    if component is None:
        raise HTTPException(status_code=404, detail="Saved component not found")
    return component


@app.delete("/api/library/components/{component_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_saved_component(component_id: str) -> Response:
    normalized_id = _saved_component_id(component_id)
    if not delete_saved_component(normalized_id):
        raise HTTPException(status_code=404, detail="Saved component not found")
    knowledge_index.reload()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/api/ai/search-components", response_model=list[ComponentSearchResult])
def search(request: SearchRequest) -> list[dict[str, object]]:
    with stage("retrieval", operation="search") as observation:
        matches = knowledge_index.search_components(
            request.query, request.limit, category=request.category, tags=request.tags,
            manim_version=request.manim_version, include_dependencies=request.include_dependencies,
        )
        observation["candidates"] = len(matches)
    return matches


@app.post("/api/ai/suggest-animation", response_model=AnimationSuggestionResponse)
def suggest_animation(request: SuggestAnimationRequest) -> AnimationSuggestionResponse:
    suggestions = knowledge_index.search_components(
        request.prompt, request.limit, execution_behavior="animation", manim_version=request.manim_version,
    )
    return AnimationSuggestionResponse(suggestions=suggestions)


@app.post("/api/ai/explain-node", response_model=NodeExplanationResponse)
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


@app.post("/api/ai/reindex", response_model=KnowledgeIndexStatus)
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


@app.post("/api/ai/generate-graph", response_model=GraphGenerationResponse)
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


@app.post("/api/ai/repair-graph", response_model=GraphRepairResponse)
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


@app.post("/api/ai/proposals", response_model=GraphProposalReview)
def ai_proposal(request: AIProposalRequest,
                run_id: Annotated[UUID | None, Header(alias="X-Proposal-Run-ID")] = None) -> GraphProposalReview:
    with track_proposal_run(str(run_id) if run_id else None, request):
        review = _build_ai_proposal(request)
        if run_id is not None:
            review = review.model_copy(update={"run_id": run_id})
        finish_proposal_run(review)
        return review


@app.get("/api/ai/proposal-runs/{run_id}", response_model=ProposalRun)
def proposal_run_status(run_id: UUID) -> ProposalRun:
    run = read_proposal_run(str(run_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Proposal run not found.")
    if run.candidate_render_job_id:
        job = render_manager.get(run.candidate_render_job_id)
        if job is not None:
            run.candidate_render = job_response(job)
    return run


@app.post("/api/ai/proposal-runs/{run_id}/stop", response_model=ProposalRun)
def stop_ai_proposal(run_id: UUID, request: StopProposalRun) -> ProposalRun:
    run = stop_proposal_run(str(run_id), request.status)
    if run.status == request.status and run.candidate_render_job_id:
        render_manager.cancel(run.candidate_render_job_id)
    return run


@app.post("/api/ai/proposal-runs/{run_id}/reject", response_model=ProposalRun)
def reject_ai_proposal(run_id: UUID) -> ProposalRun:
    try:
        run = reject_proposal_run(str(run_id))
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if run.candidate_render_job_id:
        render_manager.cancel(run.candidate_render_job_id)
    return run


@app.post("/api/ai/proposal-runs/{run_id}/render", response_model=RenderJobResponse, status_code=202)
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
        job = render_manager.create(request.graph, request.timeline, request.scene, compiled.code,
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


@app.post("/api/ai/proposal-runs/{run_id}/repair-candidate", response_model=GraphProposalReview)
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


def _verify_visual_patch(request: PatchApplication) -> None:
    if request.proposal_run_id is not None:
        run = read_proposal_run(str(request.proposal_run_id))
        if run and run.parent_run_id and run.proposal and run.proposal.visual_repair:
            candidate_id = request.patch.visual_candidate_job_id
            if candidate_id is None or str(candidate_id) != run.candidate_render_job_id:
                raise InvalidPatch("Render and check this repair candidate before applying the patch.")
            verify_candidate_manifest(run.proposal.visual_repair, request.scene_id, str(candidate_id),
                                      render_manager.manifest(str(candidate_id)))
            return
    verify_visual_patch(request, render_manager.manifest, knowledge_index)


@app.post("/api/graph-patches/apply", response_model=GraphPatchResult)
def apply_patch_to_scene(request: PatchApplication) -> GraphPatchResult:
    try:
        _verify_visual_patch(request)
        result = apply_graph_patch(request)
        if request.proposal_run_id is not None:
            if not request.patch.operations:
                raise InvalidPatch("An empty proposal cannot be approved.")
            with session_scope() as session:
                record_proposal_approval(session, request, result.ir_digest)
        return result
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/projects/{project_id}/scenes/{scene_id}/revisions", response_model=CommittedScenePatch, status_code=201)
def commit_proposal(project_id: str, scene_id: str, request: CommitScenePatch) -> CommittedScenePatch:
    try:
        return commit_scene_patch(_project_id(project_id), _scene_id(scene_id), request, verify=_verify_visual_patch)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/projects/{project_id}/scenes/{scene_id}/revisions", response_model=list[ScenePatchRevision])
def scene_patch_history(project_id: str, scene_id: str) -> list[ScenePatchRevision]:
    try:
        return list_scene_patch_revisions(_project_id(project_id), _scene_id(scene_id))
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.post("/api/graphs/validate", response_model=ValidationResult)
def validate(request: GraphRequest) -> ValidationResult:
    with stage("ir_validation") as observation:
        outcome = animation_engine.validate(request.graph, request.timeline)
        observation["outcome"] = "ok" if outcome.valid else "invalid"
        observation["issue_count"] = len(outcome.issues)
    return ValidationResult(valid=outcome.valid, issues=outcome.issues, mathFindings=outcome.math_findings)


@app.post("/api/graphs/compile", response_model=CompileResult)
def compile_scene(request: SceneCompileRequest) -> CompileResult:
    return animation_engine.compile(request.graph, request.timeline, request.scene,
                                    project_id=request.project_id, scene_id=request.scene_id)


@app.post("/api/graphs/ir", response_model=IRMigrationResponse)
def migrate_scene(request: IRMigrationRequest) -> IRMigrationResponse:
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene,
                                    project_id=request.project_id, scene_id=request.scene_id)
    if analysis.ir is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
    return IRMigrationResponse(ir=analysis.ir, digest=analysis.ir.digest())


@app.post("/api/ir/compile", response_model=CompileResult)
def compile_canonical_scene(ir: AnimationSceneIR) -> CompileResult:
    return compile_ir(ir)


@app.post("/api/graphs/preview-frame", response_model=None)
def preview_frame(request: PreviewFrameRequest) -> Response:
    preview_scene = request.scene.model_copy(update={"quality": "preview"})
    compiled = animation_engine.compile(request.graph, request.timeline, preview_scene)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    duration = max((event.start + event.duration for event in request.timeline), default=0.2)
    requested_time = min(request.time, duration)
    try:
        with stage("native_preview"):
            image, duration_ms = render_manager.preview_frame(
                compiled.code, requested_time, ir_digest=compiled.ir_digest, compiler=compiled.compiler_version,
                profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                source_map=compiled.source_map,
            )
    except PreviewRenderFailed as error:
        detail = [issue.model_dump(by_alias=True) for issue in error.diagnostics]
        raise HTTPException(status_code=503, detail=detail or str(error)) from error
    except TimeoutError as error:
        raise HTTPException(status_code=504, detail=str(error)) from error
    except (FileNotFoundError, RuntimeError, ValueError) as error:
        raise HTTPException(status_code=503, detail=f"Could not render preview frame: {error}") from error
    return Response(content=image, media_type="image/png", headers={
        "X-Preview-Duration-Ms": str(duration_ms),
        "X-Preview-Time": f"{requested_time:.6f}",
        "Cache-Control": "no-store",
    })


@app.post("/api/graphs/evaluate", response_model=EvaluatedScene)
def evaluate_graph(request: PreviewFrameRequest) -> EvaluatedScene:
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    if analysis.ir is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
    return evaluate_scene(analysis.ir, request.time)


@app.get("/api/projects", response_model=list[ProjectDocument])
def projects() -> list[ProjectDocument]:
    return list_projects()


@app.post("/api/projects", response_model=ProjectDocument, status_code=status.HTTP_201_CREATED)
def create_project(project: ProjectDocument) -> ProjectDocument:
    if get_project(project.id) is not None:
        raise HTTPException(status_code=409, detail="A project with this ID already exists")
    return save_project(project.model_copy(update={"assets": []}))


@app.get("/api/projects/{project_id}", response_model=ProjectDocument)
def read_project(project_id: str) -> ProjectDocument:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@app.put("/api/projects/{project_id}", response_model=ProjectDocument)
def update_project(project_id: str, project: ProjectDocument) -> ProjectDocument:
    canonical_id = _project_id(project_id)
    if project.id != canonical_id:
        raise HTTPException(status_code=409, detail="Project ID in the body must match the URL")
    existing = get_project(canonical_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Project not found")
    project_data = project.model_dump(by_alias=True)
    for field_name in ("scenes", "active_scene_id", "source_version"):
        if field_name not in project.model_fields_set:
            project_data[ProjectDocument.model_fields[field_name].alias or field_name] = getattr(existing, field_name)
    updated = ProjectDocument.model_validate({
        **project_data,
        "assets": [asset.model_dump(by_alias=True) for asset in existing.assets],
        "updatedAt": datetime.now(timezone.utc),
    })
    return save_project(updated)


@app.delete("/api/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_project(project_id: str) -> Response:
    canonical_id = _project_id(project_id)
    project = get_project(canonical_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        for asset in project.assets:
            if _asset_location_is_owned(asset.location, canonical_id, asset.id):
                render_manager.artifact_store.delete(asset.location)
    except Exception as error:
        raise HTTPException(status_code=502, detail="Could not remove the project's stored assets") from error
    delete_project(canonical_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/projects/{project_id}/scenes", response_model=list[SceneDocument])
def project_scenes(project_id: str) -> list[SceneDocument]:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.scenes


@app.post("/api/projects/{project_id}/scenes", response_model=SceneDocument, status_code=status.HTTP_201_CREATED)
def create_project_scene(project_id: str, request: CreateSceneRequest) -> SceneDocument:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    now = datetime.now(timezone.utc)
    scene = SceneDocument(name=request.name, createdAt=now, updatedAt=now)
    project.scenes.append(scene)
    project.active_scene_id = scene.id
    project.graph = scene.graph
    project.timeline = scene.timeline
    project.scene = scene.renderer_config
    project.updated_at = now
    save_project(project)
    return scene


@app.get("/api/projects/{project_id}/scenes/{scene_id}", response_model=SceneDocument)
def read_project_scene(project_id: str, scene_id: str) -> SceneDocument:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_scene_id = _scene_id(scene_id)
    scene = next((item for item in project.scenes if item.id == canonical_scene_id), None)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    return scene


@app.put("/api/projects/{project_id}/scenes/{scene_id}", response_model=SceneDocument)
def update_project_scene(project_id: str, scene_id: str, scene: SceneDocument) -> SceneDocument:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_scene_id = _scene_id(scene_id)
    if scene.id != canonical_scene_id:
        raise HTTPException(status_code=409, detail="Scene ID in the body must match the URL")
    index = next((index for index, item in enumerate(project.scenes) if item.id == canonical_scene_id), None)
    if index is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    updated = scene.model_copy(update={"updated_at": datetime.now(timezone.utc)})
    project.scenes[index] = updated
    if project.active_scene_id == canonical_scene_id:
        project.graph = updated.graph
        project.timeline = updated.timeline
        project.scene = updated.renderer_config
    project.updated_at = updated.updated_at
    save_project(project)
    return updated


@app.delete("/api/projects/{project_id}/scenes/{scene_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_scene(project_id: str, scene_id: str) -> Response:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_scene_id = _scene_id(scene_id)
    remaining = [item for item in project.scenes if item.id != canonical_scene_id]
    if len(remaining) == len(project.scenes):
        raise HTTPException(status_code=404, detail="Scene not found")
    if not remaining:
        raise HTTPException(status_code=409, detail="A project must contain at least one scene")
    project.scenes = remaining
    if project.active_scene_id == canonical_scene_id:
        active = remaining[0]
        project.active_scene_id = active.id
        project.graph = active.graph
        project.timeline = active.timeline
        project.scene = active.renderer_config
    project.updated_at = datetime.now(timezone.utc)
    save_project(project)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/projects/{project_id}/assets", response_model=list[ProjectAsset])
def project_assets(project_id: str) -> list[ProjectAsset]:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.assets


@app.post("/api/projects/{project_id}/assets", response_model=ProjectAsset, status_code=status.HTTP_201_CREATED)
def upload_project_asset(project_id: str, file: UploadFile = File(...)) -> ProjectAsset:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    filename = (file.filename or "asset").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if filename in {"", ".", ".."}:
        raise HTTPException(status_code=422, detail="Uploaded asset needs a valid filename")
    filename = filename[:160]
    media_type = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    max_bytes = int(os.environ.get("MANIM_STUDIO_MAX_ASSET_BYTES", str(100 * 1024 * 1024)))
    temporary_path: Path | None = None
    asset_id = str(uuid4())
    try:
        with tempfile.NamedTemporaryFile(prefix="manim-studio-asset-", suffix=Path(filename).suffix, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            size_bytes = 0
            while chunk := file.file.read(1024 * 1024):
                size_bytes += len(chunk)
                if size_bytes > max_bytes:
                    raise HTTPException(status_code=413, detail=f"{filename} is larger than the {_readable_size(max_bytes)} upload limit.")
                temporary.write(chunk)
        location = render_manager.artifact_store.persist_file(
            temporary_path, f"projects/{project.id}/assets/{asset_id}/{filename}", media_type
        )
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=502, detail="Artifact storage could not persist the uploaded asset") from error
    finally:
        file.file.close()
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    asset = ProjectAsset(id=asset_id, name=filename, mediaType=media_type, location=location, sizeBytes=size_bytes)
    project.assets.append(asset)
    project.updated_at = datetime.now(timezone.utc)
    save_project(project)
    return asset


@app.get("/api/projects/{project_id}/assets/{asset_id}", response_model=None)
def download_project_asset(project_id: str, asset_id: str) -> FileResponse | StreamingResponse:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_asset_id = _asset_id(asset_id)
    asset = next((item for item in project.assets if item.id == canonical_asset_id), None)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if not _asset_location_is_owned(asset.location, project.id, asset.id):
        raise HTTPException(status_code=404, detail="Asset not found")
    store = render_manager.artifact_store
    path = store.local_path(asset.location)
    if path is not None:
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Asset file not found")
        return FileResponse(path, media_type=asset.media_type, filename=asset.name)
    try:
        body = store.open(asset.location)
    except Exception as error:
        raise HTTPException(status_code=404, detail="Asset file not found") from error

    def stream_asset():
        try:
            while chunk := body.read(1024 * 1024):
                yield chunk
        finally:
            body.close()

    return StreamingResponse(
        stream_asset(),
        media_type=asset.media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(asset.name, safe='')}"},
    )


@app.delete("/api/projects/{project_id}/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_asset(project_id: str, asset_id: str) -> Response:
    project = get_project(_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_asset_id = _asset_id(asset_id)
    asset = next((item for item in project.assets if item.id == canonical_asset_id), None)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if not _asset_location_is_owned(asset.location, project.id, asset.id):
        raise HTTPException(status_code=404, detail="Asset not found")
    try:
        render_manager.artifact_store.delete(asset.location)
    except Exception as error:
        raise HTTPException(status_code=502, detail="Artifact storage could not delete the asset") from error
    project.assets = [item for item in project.assets if item.id != canonical_asset_id]
    project.updated_at = datetime.now(timezone.utc)
    save_project(project)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/projects/{project_id}/renders", response_model=list[RenderJobResponse])
def project_render_history(project_id: str) -> list[RenderJobResponse]:
    canonical_id = _project_id(project_id)
    if get_project(canonical_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return [job_response(job) for job in render_manager.for_project(canonical_id)]


@app.post("/api/renders", response_model=RenderJobResponse, status_code=status.HTTP_202_ACCEPTED)
def create_render(
    request: RenderRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9._~-]{16,128}$")] = None,
) -> RenderJobResponse:
    project_id = _project_id(request.project_id) if request.project_id else None
    submission = RenderSubmission.from_request(idempotency_key, request, project_id) if idempotency_key is not None else None
    try:
        if submission is not None:
            replayed = render_manager.replay_submission(submission)
            if replayed is not None:
                record("render_link", job_id=replayed.id)
                return job_response(replayed)
        if importlib.util.find_spec("manim") is None:
            raise HTTPException(status_code=503, detail="ManimCE is not installed in the API environment")
        if project_id and get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        analysis = migrate_editor_scene(request.graph, request.timeline, request.scene,
                                        project_id=project_id, scene_id=request.scene_id)
        compiled = compile_analysis(analysis)
        if not compiled.valid or compiled.code is None:
            raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
        job = render_manager.create(request.graph, request.timeline, request.scene, compiled.code, project_id,
                                    request.scene_id, request.revision, request.scene_name,
                                    source_map=compiled.source_map, ir_digest=compiled.ir_digest,
                                    compiler=compiled.compiler_version,
                                    profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                                    scene_ir=analysis.ir, submission=submission)
    except RenderSubmissionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RenderQueueUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    record("render_link", job_id=job.id)
    return job_response(job)


@app.get("/api/renders/{job_id}", response_model=RenderJobResponse)
def read_render(job_id: str) -> RenderJobResponse:
    job = render_manager.get(_render_id(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    return job_response(job)


@app.get("/api/renders/{job_id}/logs")
def render_logs(job_id: str) -> dict[str, str]:
    job_id = _render_id(job_id)
    logs = render_manager.logs(job_id)
    if logs is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    return {"logs": logs}


@app.post("/api/renders/{job_id}/cancel", response_model=RenderJobResponse)
def cancel_render(job_id: str) -> RenderJobResponse:
    job = render_manager.cancel(_render_id(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    return job_response(job)


@app.get("/api/renders/{job_id}/manifest", response_model=ArtifactManifest)
def render_manifest(job_id: str) -> ArtifactManifest:
    canonical_id = _render_id(job_id)
    manifest = render_manager.manifest(canonical_id)
    if manifest is None:
        if render_manager.get(canonical_id) is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        raise HTTPException(status_code=409, detail="This job has no completed artifact manifest")
    return manifest


@app.get("/api/renders/{job_id}/vision-review", response_model=VisionReviewState)
def get_vision_review(job_id: str) -> VisionReviewState:
    return review_state(render_manifest(job_id))


@app.post("/api/renders/{job_id}/vision-review", response_model=VisionReview)
def review_render_frames(job_id: str, request: VisionReviewRequest) -> VisionReview:
    manifest = render_manifest(job_id)
    try:
        return run_review(render_manager.artifact_store, manifest, request)
    except VisionReviewConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except VisionArtifactUnavailable as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail="Vision review could not complete. Check the configured model and try again.") from error


@app.post("/api/renders/{job_id}/visual-repair", response_model=GraphProposalReview)
def repair_visual_finding(job_id: str, request: VisualRepairRequest) -> GraphProposalReview:
    manifest = render_manifest(job_id)
    try:
        return propose_visual_repair(request, manifest, knowledge_index)
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/renders/{job_id}/artifacts", response_model=None)
def render_artifact(job_id: str) -> FileResponse | StreamingResponse:
    job_id = _render_id(job_id)
    location = render_manager.artifact_location(job_id)
    if location is None:
        job = render_manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        raise HTTPException(status_code=409, detail="Render has not produced a verified MP4 artifact")
    path = render_manager.artifact_store.local_path(location)
    if path is not None:
        return FileResponse(path, media_type="video/mp4", filename=f"manim-studio-{job_id}.mp4")
    try:
        body = render_manager.artifact_store.open(location)
    except Exception as error:
        raise HTTPException(status_code=409, detail="The verified MP4 artifact is unavailable in object storage") from error

    def stream_artifact():
        try:
            while chunk := body.read(1024 * 1024):
                yield chunk
        finally:
            body.close()

    return StreamingResponse(
        stream_artifact(),
        media_type="video/mp4",
        headers={"Content-Disposition": f'attachment; filename="manim-studio-{job_id}.mp4"'},
    )
