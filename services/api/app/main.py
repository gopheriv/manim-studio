from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import mimetypes
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4
from urllib.parse import quote, unquote, urlsplit

from fastapi import FastAPI, File, HTTPException, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from .ai import ProviderUnavailable, configured_provider, llm_is_configured
from .bundled_examples import examples_directory
from .compiler import compile_ir
from .db import database_is_ready
from .embeddings import EmbeddingError
from .engine import get_engine
from .graph_patches import (AIProposalRequest, CommittedScenePatch, CommitScenePatch, GraphPatchResult,
                            GraphProposalReview, InvalidPatch, PatchApplication, PatchConflict,
                            ScenePatchRevision, apply_graph_patch, propose_patch)
from .ir import AnimationSceneIR, IRMigrationRequest, IRMigrationResponse, migrate_editor_scene
from .knowledge import installed_manim_version, knowledge_index
from .registry import COMPONENT_BY_ID, list_components
from .rendering import RenderManager, RenderQueueUnavailable, job_response
from .schemas import (
    CompileResult,
    ComponentSearchResult,
    AnimationSuggestionResponse,
    CreateSceneRequest,
    ExplainNodeRequest,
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
    SceneConfig,
    PreviewFrameRequest,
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

app = FastAPI(
    title="Manim Studio API",
    version="0.1.0",
    description="Validated graph compilation and local ManimCE rendering for Manim Studio.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
render_manager = RenderManager()
animation_engine = get_engine()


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
    return knowledge_index.search_components(
        request.query, request.limit, category=request.category, tags=request.tags,
        manim_version=request.manim_version,
    )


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
    matched = knowledge_index.search_components(request.prompt, limit=12)
    if not matched:
        raise HTTPException(status_code=422, detail="The component registry found no relevant blocks for this request.")

    candidate_ids = {result["component"]["id"] for result in matched}
    candidate_defs = [result["component"] for result in matched]
    retrieval_evidence = [evidence for result in matched for evidence in result["evidence"]][:24]

    def add_related(component_id: str) -> None:
        if component_id in COMPONENT_BY_ID and component_id not in candidate_ids and len(candidate_defs) < 24:
            candidate_ids.add(component_id)
            candidate_defs.append(COMPONENT_BY_ID[component_id])

    object_matches = [result["component"] for result in matched
                      if any(port["type"] == "mobject" for port in result["component"]["outputs"])]
    if object_matches:
        add_related("animation.create")
    if any(result["component"]["executionBehavior"] == "scene" for result in matched):
        add_related("scene.create")
    if any(component["category"] == "Text" for component in object_matches):
        add_related("animation.write")
    if any(component["id"] == "geometry.function_graph" for component in object_matches):
        add_related("geometry.axes")
    if any(component["id"] in {"physics.projectile_path", "physics.kinematic_path", "physics.oscillation_path", "physics.spring_path"}
           for component in object_matches):
        add_related("geometry.dot")
        add_related("animation.move_along_path")
    prompt_terms = set(request.prompt.casefold().replace("-", " ").split())
    if prompt_terms & {"move", "shift", "translate", "raise", "transform", "morph"}:
        add_related("animation.shift")
        add_related("animation.transform")

    preferred_providers = (
        "geometry.axes", "three_d.axes", "plot.polar_plane", "plot.number_line", "typography.math_terms",
        "network.graph", "reactive.scalar_tracker", "scene.create", "physics.mass", "physics.force",
    )
    provider_defs = [COMPONENT_BY_ID[item] for item in preferred_providers]
    provider_defs.extend(COMPONENT_BY_ID.values())

    def provides(candidate: dict, port: dict) -> bool:
        required = set(port.get("requiresCapabilities", []))
        return any(output["type"] == port["type"] and required.issubset(output.get("capabilities", []))
                   for output in candidate["outputs"])

    index = 0
    while index < len(candidate_defs) and len(candidate_defs) < 24:
        component = candidate_defs[index]
        index += 1
        for port in component["inputs"]:
            if not port["required"] or (port["type"] == "mobject" and not port.get("requiresCapabilities")):
                continue
            if any(candidate["id"] != component["id"] and provides(candidate, port) for candidate in candidate_defs):
                continue
            companion = next((candidate for candidate in provider_defs
                              if candidate["id"] != component["id"] and provides(candidate, port)), None)
            if companion:
                add_related(companion["id"])

    try:
        provider = configured_provider()
        addition = provider.generate(request.prompt, candidate_defs, request.graph, request.timeline, retrieval_evidence)
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    existing_ids = {node.id for node in request.graph.nodes}
    generated_ids = {node.id for node in addition.nodes}
    if len(generated_ids) != len(addition.nodes) or existing_ids.intersection(generated_ids):
        raise HTTPException(status_code=422, detail="Generated node IDs must be unique and must not replace existing nodes.")

    new_nodes: list[GraphNode] = []
    rightmost = max((node.position.x for node in request.graph.nodes), default=120)
    start_x = rightmost + 250
    for index, generated in enumerate(addition.nodes):
        if generated.component_id not in candidate_ids:
            raise HTTPException(status_code=422, detail=f"Generated component '{generated.component_id}' was not retrieved for this request.")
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
    compiled = animation_engine.compile(graph, timeline, SceneConfig())
    if not compiled.valid:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    return GraphGenerationResponse(graph=graph, timeline=timeline, summary=addition.summary, retrievedComponents=matched)


@app.post("/api/ai/repair-graph", response_model=GraphRepairResponse)
def repair_graph(request: GraphRepairRequest) -> GraphRepairResponse:
    repair_prompt = request.prompt.strip() or "Repair the current graph so it validates and compiles while preserving its intended animation."
    retrieval_query = f"{repair_prompt} {' '.join(request.issues)}"
    matched = knowledge_index.search_components(retrieval_query, limit=12)
    retrieval_evidence = [evidence for result in matched for evidence in result["evidence"]][:24]
    try:
        provider = configured_provider()
        repaired = provider.repair(
            retrieval_query, list_components(), request.graph, request.timeline,
            request.issues, retrieval_evidence,
        )
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    node_ids = [node.id for node in repaired.graph.nodes]
    if len(node_ids) != len(set(node_ids)):
        raise HTTPException(status_code=422, detail="The repaired graph contains duplicate node IDs.")
    validation = animation_engine.validate(repaired.graph, repaired.timeline)
    if not validation.valid:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in validation.issues])
    compiled = animation_engine.compile(repaired.graph, repaired.timeline, SceneConfig())
    if not compiled.valid:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    return repaired


@app.post("/api/ai/proposals", response_model=GraphProposalReview)
def ai_proposal(request: AIProposalRequest) -> GraphProposalReview:
    retrieved = []
    evidence_ids = []
    if request.mode == "generate":
        if len(request.prompt.strip()) < 5:
            raise HTTPException(status_code=422, detail="Describe the animation in at least five characters.")
        result = generate_graph(GenerateGraphRequest(prompt=request.prompt, graph=request.graph, timeline=request.timeline))
        retrieved = result.retrieved_components
        evidence_ids = list(dict.fromkeys(item.record_id for match in retrieved for item in match.evidence))
    else:
        if not request.issues:
            raise HTTPException(status_code=422, detail="Compile the scene to identify issues before requesting a repair.")
        result = repair_graph(GraphRepairRequest(prompt=request.prompt, graph=request.graph, timeline=request.timeline,
                                                 issues=request.issues))
    candidate = GraphRequest(graph=result.graph, timeline=result.timeline, scene=request.scene)
    try:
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
                               ir_digest=review.ir_digest, patch=patch, retrievedComponents=retrieved)


@app.post("/api/graph-patches/apply", response_model=GraphPatchResult)
def apply_patch_to_scene(request: PatchApplication) -> GraphPatchResult:
    try:
        return apply_graph_patch(request)
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/projects/{project_id}/scenes/{scene_id}/revisions", response_model=CommittedScenePatch, status_code=201)
def commit_proposal(project_id: str, scene_id: str, request: CommitScenePatch) -> CommittedScenePatch:
    try:
        return commit_scene_patch(_project_id(project_id), _scene_id(scene_id), request)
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
    outcome = animation_engine.validate(request.graph, request.timeline)
    return ValidationResult(valid=outcome.valid, issues=outcome.issues)


@app.post("/api/graphs/compile", response_model=CompileResult)
def compile_scene(request: GraphRequest) -> CompileResult:
    return animation_engine.compile(request.graph, request.timeline, request.scene)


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
        image, duration_ms = render_manager.preview_frame(compiled.code, requested_time)
    except TimeoutError as error:
        raise HTTPException(status_code=504, detail=str(error)) from error
    except (FileNotFoundError, RuntimeError, ValueError) as error:
        raise HTTPException(status_code=503, detail=f"Could not render preview frame: {error}") from error
    return Response(content=image, media_type="image/png", headers={
        "X-Preview-Duration-Ms": str(duration_ms),
        "X-Preview-Time": f"{requested_time:.6f}",
        "Cache-Control": "no-store",
    })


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
                    raise HTTPException(status_code=413, detail=f"Asset exceeds the {max_bytes}-byte upload limit")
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
def create_render(request: RenderRequest) -> RenderJobResponse:
    if importlib.util.find_spec("manim") is None:
        raise HTTPException(status_code=503, detail="ManimCE is not installed in the API environment")
    project_id = _project_id(request.project_id) if request.project_id else None
    if project_id and get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    compiled = animation_engine.compile(request.graph, request.timeline, request.scene)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    try:
        job = render_manager.create(request.graph, request.timeline, request.scene, compiled.code, project_id,
                                    request.scene_id, request.revision, request.scene_name)
    except RenderQueueUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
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
