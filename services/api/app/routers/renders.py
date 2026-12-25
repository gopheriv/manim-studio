"""Render jobs, artifacts, manifests and post-render review."""
from __future__ import annotations

import hashlib
import importlib.util
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse

from .. import api_support
from ..account_context import hosted_mode
from ..ai import ProviderUnavailable
from ..api_support import asset_location_is_owned, parse_project_id, parse_render_id
from ..audio_policy import AUDIO_RENDER_UNAVAILABLE, audio_processing_blocked, project_audio_is_account_owned
from ..compiler import compile_analysis
from ..graph_patches import GraphProposalReview, InvalidPatch, PatchConflict
from ..ir import migrate_editor_scene
from ..proposal_runs import read_proposal_run
from ..remote_renderer import renderer_role, require_available_renderer
from ..render_identity import ArtifactManifest
from ..rendering import RenderQueueUnavailable, RenderStillActive, RenderSubmission, RenderSubmissionConflict, job_response
from ..rendering.diagnostics import sandbox_required
from ..rendering.events import render_event_stream, status_response
from ..rendering.finalizer import SUBTITLE_MEDIA_TYPES, AudioFinalizationError, ffmpeg_available
from ..rendering.history import MAX_PAGE_SIZE, PAGE_SIZE, decode_cursor, encode_cursor
from ..rendering.preflight import choose_renderer, chosen_range
from ..retrieval.knowledge import knowledge_index
from ..schemas import (
    RenderJobResponse,
    RenderRequest,
)
from ..storage import get_project, project_exists
from ..telemetry import record
from ..visual.repair import VisualRepairRequest, propose_visual_repair
from ..visual.vision_review import (
    VisionArtifactUnavailable,
    VisionReview,
    VisionReviewConflict,
    VisionReviewRequest,
    VisionReviewState,
    review_state,
    run_review,
)

router = APIRouter()


@router.get("/api/projects/{project_id}/renders", response_model=list[RenderJobResponse])
def project_render_history(project_id: str, response: Response,
                           limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = PAGE_SIZE,
                           cursor: Annotated[str | None, Query(max_length=128)] = None) -> list[RenderJobResponse]:
    """Newest first. A non-final page includes an X-Next-Cursor header for its continuation."""
    canonical_id = parse_project_id(project_id)
    if not project_exists(canonical_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        before = decode_cursor(canonical_id, cursor) if cursor is not None else None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    jobs = api_support.render_manager.for_project(canonical_id, limit=limit + 1, before=before)
    if len(jobs) > limit:
        response.headers["X-Next-Cursor"] = encode_cursor(canonical_id, jobs[limit - 1])
    return [job_response(job) for job in jobs[:limit]]


def _approved_project_id(request: RenderRequest) -> str | None:
    run = read_proposal_run(str(request.approved_run_id))
    if run is None or run.mode != "pipeline" or run.status not in {"applied", "committed"} or run.proposal is None:
        raise HTTPException(status_code=409, detail="Apply a reviewed AI lesson before exporting it.")
    approved = run.proposal
    if ((request.project_id, request.scene_id) != (run.project_id, run.scene_id)
            or (request.graph, request.timeline, request.scene) != (approved.graph, approved.timeline, approved.scene)):
        raise HTTPException(status_code=409, detail="The project, scene or revision differs from the approved lesson.")
    # Unsaved drafts have an editor identity but no project record or render history.
    if request.project_id is None or request.project_id.startswith("new:"):
        return None
    return parse_project_id(request.project_id)


@router.post("/api/renders", response_model=RenderJobResponse, status_code=status.HTTP_202_ACCEPTED)
def create_render(
    request: RenderRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9._~-]{16,128}$")] = None,
    export: Annotated[str | None, Header(alias="X-Manim-Studio-Export", pattern=r"^production$")] = None,
) -> RenderJobResponse:
    audible = any(not clip.muted for clip in request.audio_tracks)
    if audible and audio_processing_blocked():
        raise HTTPException(status_code=422, detail=AUDIO_RENDER_UNAVAILABLE)
    if renderer_role():
        return _create_renderer_job(request, idempotency_key, production_export=export == "production")
    final_export = request.approved_run_id is not None
    if final_export:
        project_id = _approved_project_id(request)
    else:
        project_id = parse_project_id(request.project_id) if request.project_id else None
    if audible and project_audio_is_account_owned(project_id):
        raise HTTPException(status_code=422, detail=AUDIO_RENDER_UNAVAILABLE)
    submission = RenderSubmission.from_request(idempotency_key, request, project_id) if idempotency_key is not None else None
    try:
        if submission is not None:
            replayed = api_support.render_manager.replay_submission(submission)
            if replayed is not None:
                record("render_link", job_id=replayed.id)
                return job_response(replayed)
        api_support.require_render_backend(require_available_renderer)
        project = get_project(project_id) if project_id else None
        if project_id and project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        if request.audio_tracks:
            if project is None:
                raise HTTPException(status_code=422, detail="Save this project before rendering with audio tracks.")
            owned_asset_ids = {
                asset.id for asset in project.assets if asset_location_is_owned(asset.location, project.id, asset.id)
            }
            missing_assets = [clip.asset_id for clip in request.audio_tracks if clip.asset_id not in owned_asset_ids]
            if missing_assets:
                raise HTTPException(status_code=422, detail=f"Unknown or unowned audio asset ID(s): {', '.join(missing_assets[:5])}")
            if audible and api_support.render_manager.queue_mode == "remote" and not ffmpeg_available():
                raise HTTPException(
                    status_code=422,
                    detail="Remote renders add audio tracks on this machine after download. Install FFmpeg here, "
                           "or mute the audio tracks to render the animation alone.",
                )
        api_support.require_scene_access(project_id, request.scene_id)
        analysis = migrate_editor_scene(request.graph, request.timeline, request.scene,
                                        project_id=request.project_id if final_export else project_id, scene_id=request.scene_id)
        compiled = compile_analysis(analysis, production_export=True) if final_export else compile_analysis(analysis)
        if not compiled.valid or compiled.code is None:
            raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
        renderer_backend, formulas = choose_renderer(request, compiled)
        serialized_audio = [clip.model_dump(mode="json", by_alias=True) for clip in request.audio_tracks] or None
        warm_options = {}
        if (renderer_backend == "cairo" and api_support.render_manager.queue_mode == "local"
                and not hosted_mode() and not sandbox_required()):
            warm_options["compiled_source_hash"] = hashlib.sha256(compiled.code.encode("utf-8")).hexdigest()
        job = api_support.render_manager.create(request.graph, request.timeline, request.scene, compiled.code, project_id,
                                    request.scene_id, request.revision, request.scene_name,
                                    source_map=compiled.source_map, ir_digest=compiled.ir_digest,
                                    compiler=compiled.compiler_version,
                                    profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
                                    scene_ir=analysis.ir, submission=submission, production_export=final_export,
                                    renderer_backend=renderer_backend, formulas=formulas, audio_tracks=serialized_audio,
                                    force_rerender=request.force_rerender, render_range=chosen_range(request),
                                    **warm_options)
    except AudioFinalizationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except RenderSubmissionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RenderQueueUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    record("render_link", job_id=job.id)
    return job_response(job)


def _create_renderer_job(request: RenderRequest, idempotency_key: str | None, *, production_export: bool) -> RenderJobResponse:
    """On the private renderer: render the editor's scene. The renderer stores no projects, so the project ID is only
    part of the compiled scene's identity, which must match what the editor compiled."""
    if request.approved_run_id is not None:
        raise HTTPException(status_code=422, detail="The renderer takes the scene itself, not an approved AI run.")
    if idempotency_key is None:
        raise HTTPException(status_code=422, detail="The renderer requires an Idempotency-Key.")
    label = parse_project_id(request.project_id) if request.project_id else None
    submission = RenderSubmission.from_request(idempotency_key, request, label)
    try:
        replayed = api_support.render_manager.replay_submission(submission)
        if replayed is not None:
            return job_response(replayed)
        if importlib.util.find_spec("manim") is None:
            raise HTTPException(status_code=503, detail="ManimCE is not installed on the renderer.")
        analysis = migrate_editor_scene(request.graph, request.timeline, request.scene, project_id=label,
                                        scene_id=request.scene_id)
        compiled = compile_analysis(analysis, production_export=production_export)
        if not compiled.valid or compiled.code is None:
            raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])
        renderer_backend, formulas = choose_renderer(request, compiled)
        job = api_support.render_manager.create(
            request.graph, request.timeline, request.scene, compiled.code, None, request.scene_id, request.revision,
            request.scene_name, source_map=compiled.source_map, ir_digest=compiled.ir_digest,
            compiler=compiled.compiler_version,
            profile=compiled.render_profile.model_dump(by_alias=True) if compiled.render_profile else None,
            scene_ir=analysis.ir, submission=submission, production_export=production_export,
            renderer_backend=renderer_backend, formulas=formulas, render_range=chosen_range(request))
    except RenderSubmissionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RenderQueueUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    record("render_link", job_id=job.id)
    return job_response(job)


@router.get("/api/renders/{job_id}", response_model=RenderJobResponse)
def read_render(job_id: str) -> RenderJobResponse:
    job = api_support.render_manager.get(parse_render_id(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    return status_response(api_support.render_manager, job)


@router.get("/api/renders/{job_id}/events", response_class=StreamingResponse,
            responses={200: {"content": {"text/event-stream": {}}}})
async def render_events(job_id: str, request: Request) -> StreamingResponse:
    return await render_event_stream(api_support.render_manager, parse_render_id(job_id), request)


@router.get("/api/renders/{job_id}/logs")
def render_logs(job_id: str) -> dict[str, str]:
    job_id = parse_render_id(job_id)
    logs = api_support.render_manager.logs(job_id)
    if logs is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    return {"logs": logs}


@router.post("/api/renders/{job_id}/cancel", response_model=RenderJobResponse)
def cancel_render(job_id: str) -> RenderJobResponse:
    job = api_support.render_manager.cancel(parse_render_id(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    return job_response(job)


@router.delete("/api/renders/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_render(job_id: str) -> Response:
    try:
        deleted = api_support.render_manager.delete(parse_render_id(job_id))
    except RenderStillActive as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if not deleted:
        raise HTTPException(status_code=404, detail="Render job not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/renders/{job_id}/manifest", response_model=ArtifactManifest)
def render_manifest(job_id: str) -> ArtifactManifest:
    canonical_id = parse_render_id(job_id)
    manifest = api_support.render_manager.manifest(canonical_id)
    if manifest is None:
        if api_support.render_manager.get(canonical_id) is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        raise HTTPException(status_code=409, detail="This job has no completed artifact manifest")
    return manifest


@router.get("/api/renders/{job_id}/vision-review", response_model=VisionReviewState)
def get_vision_review(job_id: str) -> VisionReviewState:
    return review_state(render_manifest(job_id))


@router.post("/api/renders/{job_id}/vision-review", response_model=VisionReview)
def review_render_frames(job_id: str, request: VisionReviewRequest) -> VisionReview:
    manifest = render_manifest(job_id)
    try:
        return run_review(api_support.render_manager.artifact_store, manifest, request)
    except VisionReviewConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except VisionArtifactUnavailable as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ProviderUnavailable as error:
        raise HTTPException(status_code=503, detail="Vision review could not complete. Check the configured model and try again.") from error


@router.post("/api/renders/{job_id}/visual-repair", response_model=GraphProposalReview)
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


@router.get("/api/renders/{job_id}/artifacts", response_model=None)
def render_artifact(job_id: str) -> FileResponse | StreamingResponse:
    job_id = parse_render_id(job_id)
    location = api_support.render_manager.artifact_location(job_id)
    if location is None:
        job = api_support.render_manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Render job not found")
        raise HTTPException(status_code=409, detail="Render has not produced a verified MP4 artifact")
    path = api_support.render_manager.artifact_store.local_path(location)
    if path is not None:
        return FileResponse(path, media_type="video/mp4", filename=f"manim-studio-{job_id}.mp4")
    try:
        body = api_support.render_manager.artifact_store.open(location)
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


@router.get("/api/renders/{job_id}/subtitles.{ext}", response_model=None)
def render_subtitles(job_id: str, ext: Literal["srt", "vtt"]) -> FileResponse | StreamingResponse:
    canonical_id = parse_render_id(job_id)
    manager = api_support.render_manager
    if manager.get(canonical_id) is None:
        raise HTTPException(status_code=404, detail="Render job not found")
    location = manager.subtitle_location(canonical_id, ext)
    if location is None:
        raise HTTPException(status_code=404, detail="This render has no subtitle track")
    media_type = SUBTITLE_MEDIA_TYPES[ext]
    filename = f"manim-studio-{canonical_id}.{ext}"
    path = manager.artifact_store.local_path(location)
    if path is not None:
        if not path.is_file():
            raise HTTPException(status_code=404, detail="This render has no subtitle track")
        return FileResponse(path, media_type=media_type, filename=filename)
    try:
        body = manager.artifact_store.open(location)
    except Exception as error:
        raise HTTPException(status_code=409, detail="The subtitle track is unavailable in object storage") from error

    def stream_subtitles():
        try:
            while chunk := body.read(256 * 1024):
                yield chunk
        finally:
            body.close()

    return StreamingResponse(
        stream_subtitles(),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
