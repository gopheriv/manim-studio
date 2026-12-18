"""Validation, compilation, IR, previews and transactional graph patches."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from .. import api_support
from ..account_quotas import admit_preview
from ..api_support import animation_engine, parse_project_id, parse_scene_id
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
from ..ir import AnimationSceneIR, IRMigrationRequest, IRMigrationResponse, migrate_editor_scene
from ..pipeline.visual_twin import TwinReport, run_twin
from ..proposal_runs import read_proposal_run, record_proposal_approval
from ..remote_renderer import (
    RendererRejected,
    RendererUnavailable,
    effective_default_backend,
    remote_queue,
    require_available_renderer,
)
from ..rendering import PreviewRenderFailed, sandbox_required
from ..retrieval.knowledge import knowledge_index
from ..scene_evaluator import EvaluatedScene, evaluate_scene
from ..schemas import (
    CompileResult,
    GraphRequest,
    PreviewFrameRequest,
    SceneCompileRequest,
    ValidationResult,
)
from ..storage import commit_scene_patch, list_scene_patch_revisions
from ..telemetry import stage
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
    return ValidationResult(valid=outcome.valid, issues=outcome.issues, mathFindings=outcome.math_findings)


@router.post("/api/graphs/compile", response_model=CompileResult)
def compile_scene(request: SceneCompileRequest) -> CompileResult:
    api_support.require_scene_access(request.project_id, request.scene_id)
    return animation_engine.compile(request.graph, request.timeline, request.scene,
                                    project_id=request.project_id, scene_id=request.scene_id)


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
    return compile_ir(ir)


@router.post("/api/graphs/preview-frame", response_model=None)
def preview_frame(request: PreviewFrameRequest) -> Response:
    admit_preview()
    backend = request.renderer_backend or effective_default_backend()
    if remote_queue():
        return _remote_preview_frame(request, backend)
    if backend == "opengl" and sandbox_required():
        raise HTTPException(
            status_code=422,
            detail="OpenGL GPU previews are unavailable inside the CPU container sandbox. "
                   "Switch the preview to Cairo or use a GPU remote renderer.",
        )
    preview_scene = request.scene.model_copy(update={"quality": "preview"})
    compiled = animation_engine.compile(request.graph, request.timeline, preview_scene)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    duration = max((event.start + event.duration for event in request.timeline), default=0.2)
    requested_time = min(request.time, duration)
    backend_options = {"renderer_backend": backend} if backend != "cairo" else {}
    try:
        with stage("native_preview"):
            image, duration_ms = api_support.render_manager.preview_frame(
                compiled.code, requested_time, ir_digest=compiled.ir_digest, compiler=compiled.compiler_version,
                profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                source_map=compiled.source_map, **backend_options,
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


def _remote_preview_frame(request: PreviewFrameRequest, backend: str = "cairo") -> Response:
    """Still frames come from the private renderer too; Manim never starts on this machine in remote mode."""
    preview_scene = request.scene.model_copy(update={"quality": "preview"})
    compiled = animation_engine.compile(request.graph, request.timeline, preview_scene)
    if not compiled.valid or compiled.code is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
    payload = request.model_dump(mode="json", by_alias=True)
    if backend != "cairo":  # The renderer applies the selected backend (it rejects OpenGL inside a CPU sandbox).
        payload["rendererBackend"] = backend
    try:
        renderer = require_available_renderer()
        with stage("remote_preview"):
            image, headers = renderer.preview_frame(payload, timeout=api_support.render_manager.timeout_seconds + 30)
    except RendererUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RendererRejected as error:
        status_code = error.status if error.status in {422, 503, 504} else 503
        detail = error.detail if isinstance(error.detail, (str, list)) else str(error)
        raise HTTPException(status_code=status_code, detail=detail) from error
    return Response(content=image, media_type="image/png", headers={**headers, "Cache-Control": "no-store"})


@router.post("/api/graphs/evaluate", response_model=EvaluatedScene)
def evaluate_graph(request: PreviewFrameRequest) -> EvaluatedScene:
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    if analysis.ir is None:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
    return evaluate_scene(analysis.ir, request.time)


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
