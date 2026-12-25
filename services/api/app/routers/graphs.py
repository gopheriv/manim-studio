"""Validation, compilation, IR, previews and transactional graph patches."""
from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from threading import Lock
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import Field

from .. import api_support
from ..account_context import account_id, hosted_mode
from ..account_quotas import admit_preview
from ..api_support import animation_engine, parse_project_id, parse_scene_id
from ..bypass import active_scene
from ..compiler import compile_ir
from ..db import session_scope
from ..graph_patches import (
    CommitScenePatch,
    CommittedScenePatch,
    GraphPatchResult,
    InvalidPatch,
    PatchApplication,
    PatchConflict,
    ScenePatchRevision,
    apply_graph_patch,
)
from ..ir import AnimationSceneIR, IRMigrationRequest, IRMigrationResponse, migrate_editor_scene, to_editor_scene
from ..pipeline.visual_twin import TwinReport, run_twin
from ..proposal_runs import read_proposal_run, record_proposal_approval
from ..remote_renderer import (
    RendererRejected,
    RendererUnavailable,
    remote_queue,
    renderer_role,
    require_available_renderer,
)
from ..rendering import PreviewRenderFailed, sandbox_required
from ..rendering.preflight import choose_renderer, scene_requirements
from ..rendering.preview_sections import section_enabled
from ..retrieval.knowledge import knowledge_index
from ..scene_evaluator import EvaluatedScene, PreparedEvaluation
from ..schemas import (
    CompileResult,
    GraphRequest,
    PreviewFrameRequest,
    SceneCompileRequest,
    StrictModel,
    ValidationResult,
)
from ..storage import commit_scene_patch, get_project, list_scene_patch_revisions
from ..telemetry import record, stage
from ..visual.repair import verify_candidate_manifest, verify_visual_patch

router = APIRouter()


@router.post("/api/graph-patches/apply", response_model=GraphPatchResult)
def apply_patch_to_scene(request: PatchApplication) -> GraphPatchResult:
    api_support.require_scene_access(request.project_id, request.scene_id)
    try:
        verify_patch_evidence(request)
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


@router.post("/api/projects/{project_id}/scenes/{scene_id}/revisions", response_model=CommittedScenePatch, status_code=201)
def commit_proposal(project_id: str, scene_id: str, request: CommitScenePatch) -> CommittedScenePatch:
    try:
        return commit_scene_patch(parse_project_id(project_id), parse_scene_id(scene_id), request, verify=verify_patch_evidence)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidPatch as error:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/api/projects/{project_id}/scenes/{scene_id}/revisions", response_model=list[ScenePatchRevision])
def scene_patch_history(project_id: str, scene_id: str) -> list[ScenePatchRevision]:
    try:
        return list_scene_patch_revisions(parse_project_id(project_id), parse_scene_id(scene_id))
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/api/graphs/validate", response_model=ValidationResult)
def validate(request: GraphRequest) -> ValidationResult:
    with stage("ir_validation") as observation:
        outcome = animation_engine.validate(request.graph, request.timeline)
        observation["outcome"] = "ok" if outcome.valid else "invalid"
        observation["issue_count"] = len(outcome.issues)
    return ValidationResult(valid=outcome.valid, issues=outcome.issues, mathFindings=outcome.math_findings,
                            requirements=scene_requirements(request.graph, request.timeline, request.scene))


@router.post("/api/graphs/compile", response_model=CompileResult)
def compile_scene(request: SceneCompileRequest) -> CompileResult:
    api_support.require_scene_access(request.project_id, request.scene_id)
    compiled = animation_engine.compile(request.graph, request.timeline, request.scene,
                                        project_id=request.project_id, scene_id=request.scene_id)
    if not compiled.valid:
        return compiled
    return compiled.model_copy(update={
        "requirements": scene_requirements(request.graph, request.timeline, request.scene, compiled)})


@router.post("/api/graphs/ir", response_model=IRMigrationResponse)
def migrate_scene(request: IRMigrationRequest) -> IRMigrationResponse:
    api_support.require_scene_access(request.project_id, request.scene_id)
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene,
                                    project_id=request.project_id, scene_id=request.scene_id)
    if analysis.ir is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
    return IRMigrationResponse(ir=analysis.ir, digest=analysis.ir.digest())


@router.post("/api/ir/compile", response_model=CompileResult)
def compile_canonical_scene(ir: AnimationSceneIR) -> CompileResult:
    compiled = compile_ir(ir)
    if not compiled.valid:
        return compiled
    editor = to_editor_scene(ir)
    return compiled.model_copy(update={
        "requirements": scene_requirements(editor.graph, editor.timeline, editor.scene, compiled)})


def _local_preview_optimizations(backend: str) -> bool:
    return (
        backend == "cairo" and api_support.render_manager.queue_mode == "local"
        and not hosted_mode() and not sandbox_required() and not renderer_role()
    )


def _preview_section_scope(request: PreviewFrameRequest) -> tuple[str, str] | None:
    """Only an actual saved scene can opt into a local incremental-preview namespace."""
    if not section_enabled() or not request.project_id or not request.scene_id:
        return None
    try:
        project_id = str(UUID(request.project_id))
    except ValueError:
        return None
    project = get_project(project_id)
    if project is None or not any(scene.id == request.scene_id for scene in project.scenes):
        record("preview_section_scope", hit=False, reason="scene_not_in_scope")
        return None
    return project_id, request.scene_id


@router.post("/api/graphs/preview-frame", response_model=None)
def preview_frame(request: PreviewFrameRequest) -> Response:
    admit_preview()
    if remote_queue():
        return _remote_preview_frame(request)
    if request.renderer_backend == "opengl" and sandbox_required():
        raise HTTPException(
            status_code=422,
            detail="OpenGL GPU previews are unavailable inside the CPU container sandbox. "
                   "Switch the preview to Cairo or use a GPU remote renderer.",
        )
    preview_scene = request.scene.model_copy(update={"quality": "preview"})
    compiled = animation_engine.compile(request.graph, request.timeline, preview_scene)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    backend, formulas = choose_renderer(request, compiled)
    _, events = active_scene(request.graph, request.timeline)
    duration = max((event.start + event.duration for event in events), default=0.2)
    requested_time = min(request.time, duration)
    backend_options = {"renderer_backend": backend} if backend != "cairo" else {}
    if formulas != "latex":
        backend_options["formulas"] = formulas
    optimizations = {}
    if _local_preview_optimizations(backend):
        optimizations["compiled_source_hash"] = hashlib.sha256(compiled.code.encode("utf-8")).hexdigest()
        if scope := _preview_section_scope(request):
            optimizations["section_scope"] = scope
    try:
        with stage("native_preview"):
            image, duration_ms = api_support.render_manager.preview_frame(
                compiled.code, requested_time, ir_digest=compiled.ir_digest, compiler=compiled.compiler_version,
                profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                source_map=compiled.source_map, **backend_options, **optimizations,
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


def _remote_preview_frame(request: PreviewFrameRequest) -> Response:
    """Still frames come from the private renderer too; Manim never starts on this machine in remote mode."""
    preview_scene = request.scene.model_copy(update={"quality": "preview"})
    compiled = animation_engine.compile(request.graph, request.timeline, preview_scene)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    try:
        renderer = require_available_renderer()
    except RendererUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    backend, formulas = choose_renderer(request, compiled)
    payload = request.model_dump(mode="json", by_alias=True, exclude={"project_id", "scene_id", "formulas"})
    if backend != "cairo":  # The renderer applies the selected backend (it rejects OpenGL inside a CPU sandbox).
        payload["rendererBackend"] = backend
    if formulas != "latex":
        payload["formulas"] = formulas
    try:
        with stage("remote_preview"):
            image, headers = renderer.preview_frame(payload, timeout=api_support.render_manager.timeout_seconds + 30)
    except RendererUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RendererRejected as error:
        status_code = error.status if error.status in {422, 503, 504} else 503
        detail = error.detail if isinstance(error.detail, (str, list)) else str(error)
        raise HTTPException(status_code=status_code, detail=detail) from error
    return Response(content=image, media_type="image/png", headers={**headers, "Cache-Control": "no-store"})


# Keys never contain raw graph data. Large valid scenes still evaluate normally but do not
# enter long-lived storage. The component registry and evaluator code are fixed for this process.
_MAX_EVALUATION_ENTRIES = 16
_MAX_EVALUATION_BYTES = 256 * 1024
_evaluation_cache: OrderedDict[tuple[str | None, bytes], PreparedEvaluation] = OrderedDict()
_evaluation_lock = Lock()


def _evaluation_key(request: GraphRequest) -> tuple[str | None, bytes] | None:
    # Array order (including wires with the same target), parameter types, scene config and
    # explicit event IDs affect validation/lowering. Missing timeline IDs get generated during
    # decoding but lowered deterministically from their node IDs: do not hash those random IDs.
    # Canvas positions are never consulted by graph validation or lowering.
    try:
        body = {"graph": request.graph.model_dump(exclude={"nodes": {"__all__": {"position"}}}),
                "scene": request.scene.model_dump(),
                "timeline": [event.model_dump(exclude={"id"} if "id" not in event.model_fields_set else set())
                             for event in request.timeline]}
        data = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    except (ValueError, TypeError, RecursionError):
        # Preserve normal validation diagnostics for noncanonical input, without caching it.
        return None
    if len(data) > _MAX_EVALUATION_BYTES:
        return None
    return account_id.get(), hashlib.sha256(data).digest()


def _prepared_evaluation(request: GraphRequest) -> PreparedEvaluation:
    key = _evaluation_key(request)
    if key is not None:
        with _evaluation_lock:
            if key in _evaluation_cache:
                _evaluation_cache.move_to_end(key)
                return _evaluation_cache[key]
    # Do not serialize unrelated users behind a long graph validation, or cache failures.
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    if analysis.ir is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
    result = PreparedEvaluation(analysis.ir)
    if key is None or result.canonical_size > _MAX_EVALUATION_BYTES:
        return result
    with _evaluation_lock:
        winner = _evaluation_cache.setdefault(key, result)
        _evaluation_cache.move_to_end(key)
        while len(_evaluation_cache) > _MAX_EVALUATION_ENTRIES:
            _evaluation_cache.popitem(last=False)
        return winner


class EvaluateBatchRequest(GraphRequest):
    times: list[Annotated[float, Field(ge=0, le=3600, allow_inf_nan=False)]] = Field(min_length=1, max_length=8)


class EvaluatedBatch(StrictModel):
    frames: list[EvaluatedScene]


class EvaluateDigestRequest(StrictModel):
    """A scene this account has evaluated before, named by the `irDigest` of the answer."""

    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    times: list[Annotated[float, Field(ge=0, le=3600, allow_inf_nan=False)]] = Field(min_length=1, max_length=8)


@router.post("/api/graphs/evaluate", response_model=EvaluatedScene)
def evaluate_graph(request: PreviewFrameRequest) -> EvaluatedScene:
    return _prepared_evaluation(request).at(request.time)


@router.post("/api/graphs/evaluate-digest", response_model=EvaluatedBatch)
def evaluate_known_scene(request: EvaluateDigestRequest) -> EvaluatedBatch:
    """Frames of a scene that is still prepared here. 404 tells the client to send the scene again: another worker may
    have answered before, or the scene has left the cache."""
    with _evaluation_lock:
        key = next((key for key, scene in _evaluation_cache.items() if key[0] == account_id.get() and scene.digest == request.digest), None)
        if key is None:
            raise HTTPException(status_code=404, detail="Send the scene again to evaluate it.")
        _evaluation_cache.move_to_end(key)
        scene = _evaluation_cache[key]
    return EvaluatedBatch(frames=[scene.at(time) for time in request.times])


@router.post("/api/graphs/evaluate-batch", response_model=EvaluatedBatch)
def evaluate_graph_batch(request: EvaluateBatchRequest) -> EvaluatedBatch:
    """Bounded read-ahead for the approximate stage, preserving caller order and single-frame clamping."""
    scene = _prepared_evaluation(request)
    return EvaluatedBatch(frames=[scene.at(t) for t in request.times])


@router.post("/api/graphs/twin", response_model=TwinReport)
def check_visual_twin(request: GraphRequest) -> TwinReport:
    """Simulate the scene without Manim and report off-screen, clipped, overlapping and empty frames."""
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    if analysis.ir is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
    with stage("visual_twin"):
        return run_twin(analysis.ir)


def verify_patch_evidence(request: PatchApplication) -> None:
    """Reject visual-repair patches that were not rendered and checked as the reviewed candidate."""
    if request.proposal_run_id is not None:
        run = read_proposal_run(str(request.proposal_run_id))
        if run and run.parent_run_id and run.proposal and run.proposal.visual_repair:
            candidate_id = request.patch.visual_candidate_job_id
            if candidate_id is None or str(candidate_id) != run.candidate_render_job_id:
                raise InvalidPatch("Render and check this repair candidate before applying the patch.")
            verify_candidate_manifest(run.proposal.visual_repair, request.scene_id, str(candidate_id),
                                      api_support.render_manager.manifest(str(candidate_id)))
            return
    verify_visual_patch(request, api_support.render_manager.manifest, knowledge_index)
