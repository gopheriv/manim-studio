"""Projects, scenes and project assets."""
from __future__ import annotations

import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import AwareDatetime

from .. import api_support
from ..account_context import account_id
from ..account_quotas import ensure_storage_space
from ..api_support import asset_location_is_owned, parse_asset_id, parse_project_id, parse_scene_id, readable_size
from ..db import session_scope
from ..graph_patches import PatchConflict
from ..schemas import (
    CreateSceneRequest,
    ProjectAsset,
    ProjectDocument,
    ProjectSummary,
    SceneDocument,
)
from ..services.assets import (
    max_asset_bytes as _max_asset_bytes,
)
from ..services.assets import (
    normalize_media_type as _normalize_media_type,
)
from ..services.assets import (
    remove_project_files,
)
from ..services.assets import (
    require_canonical_uuid as _require_canonical_uuid,
)
from ..services.assets import (
    validate_project_ids as _validate_project_ids,
)
from ..storage import delete_project, edit_project_assets, get_project, list_project_summaries, list_projects, project_exists, save_project

router = APIRouter()


@router.get("/api/projects", response_model=list[ProjectSummary] | list[ProjectDocument])
def projects(summary: bool = False) -> list[ProjectSummary] | list[ProjectDocument]:
    return list_project_summaries() if summary else list_projects()


@router.post("/api/projects", response_model=ProjectDocument, status_code=status.HTTP_201_CREATED)
def create_project(project: ProjectDocument) -> ProjectDocument:
    _validate_project_ids(project)
    if project_exists(project.id):
        raise HTTPException(status_code=409, detail="A project with this ID already exists")
    try:
        return save_project(project.model_copy(update={"assets": []}))
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/api/projects/{project_id}", response_model=ProjectDocument)
def read_project(project_id: str) -> ProjectDocument:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.put("/api/projects/{project_id}", response_model=ProjectDocument)
def update_project(project_id: str, project: ProjectDocument,
                   expected_updated_at: Annotated[AwareDatetime | None, Query(alias="expectedUpdatedAt")] = None) -> ProjectDocument:
    canonical_id = parse_project_id(project_id)
    _validate_project_ids(project)
    if project.id != canonical_id:
        raise HTTPException(status_code=409, detail="Project ID in the body must match the URL")
    existing = get_project(canonical_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Project not found")
    project_data = project.model_dump(by_alias=True)
    for field_name in ("scenes", "active_scene_id", "source_version", "audio_tracks", "chapters"):
        if field_name not in project.model_fields_set:
            project_data[ProjectDocument.model_fields[field_name].alias or field_name] = getattr(existing, field_name)
    updated = ProjectDocument.model_validate({
        **project_data,
        "assets": [asset.model_dump(by_alias=True) for asset in existing.assets],
        "updatedAt": datetime.now(UTC),
    })
    try:
        return save_project(updated, expected_updated_at)
    except PatchConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.delete("/api/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_project(project_id: str) -> Response:
    canonical_id = parse_project_id(project_id)
    # Render history is durable: renders outlive the project (project_id becomes NULL) and stay listed,
    # and deletable, under GET /api/account/storage, so their MP4s never hold quota out of reach.
    try:
        removed = delete_project(canonical_id, remove_assets=remove_project_files(canonical_id))
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=502, detail="Could not remove the project's stored assets") from error
    if not removed:
        raise HTTPException(status_code=404, detail="Project not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/projects/{project_id}/scenes", response_model=list[SceneDocument])
def project_scenes(project_id: str) -> list[SceneDocument]:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.scenes


@router.post("/api/projects/{project_id}/scenes", response_model=SceneDocument, status_code=status.HTTP_201_CREATED)
def create_project_scene(project_id: str, request: CreateSceneRequest) -> SceneDocument:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    now = datetime.now(UTC)
    scene = SceneDocument(name=request.name, createdAt=now, updatedAt=now)
    project.scenes.append(scene)
    project.active_scene_id = scene.id
    project.graph = scene.graph
    project.timeline = scene.timeline
    project.audio_tracks = scene.audio_tracks
    project.chapters = scene.chapters
    project.scene = scene.renderer_config
    project.updated_at = now
    save_project(project)
    return scene


@router.get("/api/projects/{project_id}/scenes/{scene_id}", response_model=SceneDocument)
def read_project_scene(project_id: str, scene_id: str) -> SceneDocument:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_scene_id = parse_scene_id(scene_id)
    scene = next((item for item in project.scenes if item.id == canonical_scene_id), None)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    return scene


@router.put("/api/projects/{project_id}/scenes/{scene_id}", response_model=SceneDocument)
def update_project_scene(project_id: str, scene_id: str, scene: SceneDocument) -> SceneDocument:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_scene_id = parse_scene_id(scene_id)
    _require_canonical_uuid(scene.id, "Scene ID")
    if scene.id != canonical_scene_id:
        raise HTTPException(status_code=409, detail="Scene ID in the body must match the URL")
    index = next((index for index, item in enumerate(project.scenes) if item.id == canonical_scene_id), None)
    if index is None:
        raise HTTPException(status_code=404, detail="Scene not found")
    updated = scene.model_copy(update={"updated_at": datetime.now(UTC)})
    project.scenes[index] = updated
    if project.active_scene_id == canonical_scene_id:
        project.graph = updated.graph
        project.timeline = updated.timeline
        project.audio_tracks = updated.audio_tracks
        project.chapters = updated.chapters
        project.scene = updated.renderer_config
    project.updated_at = updated.updated_at
    save_project(project)
    return updated


@router.delete("/api/projects/{project_id}/scenes/{scene_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_scene(project_id: str, scene_id: str) -> Response:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_scene_id = parse_scene_id(scene_id)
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
        project.audio_tracks = active.audio_tracks
        project.chapters = active.chapters
        project.scene = active.renderer_config
    project.updated_at = datetime.now(UTC)
    save_project(project)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/projects/{project_id}/assets", response_model=list[ProjectAsset])
def project_assets(project_id: str) -> list[ProjectAsset]:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.assets


@router.post("/api/projects/{project_id}/assets", response_model=ProjectAsset, status_code=status.HTTP_201_CREATED)
def upload_project_asset(project_id: str, file: Annotated[UploadFile, File()]) -> ProjectAsset:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    temporary_path: Path | None = None
    asset_id = str(uuid4())
    location: str | None = None
    store = api_support.render_manager.artifact_store
    try:
        if owner := account_id.get():
            with session_scope() as session:
                ensure_storage_space(session, owner, 1)
        filename = (file.filename or "asset").replace("\\", "/").rsplit("/", 1)[-1].strip()
        if filename in {"", ".", ".."}:
            raise HTTPException(status_code=422, detail="Uploaded asset needs a valid filename")
        filename = filename[:160]
        media_type = _normalize_media_type(file.content_type, filename)
        max_bytes = _max_asset_bytes()
        with tempfile.NamedTemporaryFile(prefix="manim-studio-asset-", suffix=Path(filename).suffix, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            size_bytes = 0
            while chunk := file.file.read(1024 * 1024):
                size_bytes += len(chunk)
                if size_bytes > max_bytes:
                    raise HTTPException(status_code=413, detail=f"{filename} is larger than the {readable_size(max_bytes)} upload limit.")
                temporary.write(chunk)
        with edit_project_assets(project.id, size_bytes) as assets:
            location = store.persist_file(temporary_path, f"projects/{project.id}/assets/{asset_id}/{filename}", media_type)
            asset = ProjectAsset(id=asset_id, name=filename, mediaType=media_type, location=location, sizeBytes=size_bytes)
            assets.append(asset)
    except HTTPException:
        raise
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Project not found") from error
    except Exception as error:
        if location is not None:
            with suppress(Exception):
                store.delete(location)
        raise HTTPException(status_code=502, detail="Artifact storage could not persist the uploaded asset") from error
    finally:
        file.file.close()
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return asset


@router.get("/api/projects/{project_id}/assets/{asset_id}", response_model=None)
def download_project_asset(project_id: str, asset_id: str) -> FileResponse | StreamingResponse:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_asset_id = parse_asset_id(asset_id)
    asset = next((item for item in project.assets if item.id == canonical_asset_id), None)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if not asset_location_is_owned(asset.location, project.id, asset.id):
        raise HTTPException(status_code=404, detail="Asset not found")
    store = api_support.render_manager.artifact_store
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


@router.delete("/api/projects/{project_id}/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_asset(project_id: str, asset_id: str) -> Response:
    project_id = parse_project_id(project_id)
    canonical_asset_id = parse_asset_id(asset_id)
    try:
        with edit_project_assets(project_id) as assets:
            asset = next((item for item in assets if item.id == canonical_asset_id), None)
            if asset is None or not asset_location_is_owned(asset.location, project_id, asset.id):
                raise HTTPException(status_code=404, detail="Asset not found")
            api_support.render_manager.artifact_store.delete(asset.location)
            assets.remove(asset)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Project not found") from error
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=502, detail="Artifact storage could not delete the asset") from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


