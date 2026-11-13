"""Projects, scenes and project assets."""
from __future__ import annotations

import mimetypes
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse

from .. import api_support
from ..api_support import asset_location_is_owned, parse_asset_id, parse_project_id, parse_scene_id, readable_size
from ..schemas import (
    CreateSceneRequest,
    ProjectAsset,
    ProjectDocument,
    SceneDocument,
)
from ..storage import delete_project, get_project, list_projects, save_project

router = APIRouter()


@router.get("/api/projects", response_model=list[ProjectDocument])
def projects() -> list[ProjectDocument]:
    return list_projects()


@router.post("/api/projects", response_model=ProjectDocument, status_code=status.HTTP_201_CREATED)
def create_project(project: ProjectDocument) -> ProjectDocument:
    if get_project(project.id) is not None:
        raise HTTPException(status_code=409, detail="A project with this ID already exists")
    return save_project(project.model_copy(update={"assets": []}))


@router.get("/api/projects/{project_id}", response_model=ProjectDocument)
def read_project(project_id: str) -> ProjectDocument:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.put("/api/projects/{project_id}", response_model=ProjectDocument)
def update_project(project_id: str, project: ProjectDocument) -> ProjectDocument:
    canonical_id = parse_project_id(project_id)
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


@router.delete("/api/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_project(project_id: str) -> Response:
    canonical_id = parse_project_id(project_id)
    project = get_project(canonical_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        for asset in project.assets:
            if asset_location_is_owned(asset.location, canonical_id, asset.id):
                api_support.render_manager.artifact_store.delete(asset.location)
    except Exception as error:
        raise HTTPException(status_code=502, detail="Could not remove the project's stored assets") from error
    delete_project(canonical_id)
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
        project.scene = active.renderer_config
    project.updated_at = datetime.now(timezone.utc)
    save_project(project)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/projects/{project_id}/assets", response_model=list[ProjectAsset])
def project_assets(project_id: str) -> list[ProjectAsset]:
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.assets


@router.post("/api/projects/{project_id}/assets", response_model=ProjectAsset, status_code=status.HTTP_201_CREATED)
def upload_project_asset(project_id: str, file: UploadFile = File(...)) -> ProjectAsset:
    project = get_project(parse_project_id(project_id))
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
                    raise HTTPException(status_code=413, detail=f"{filename} is larger than the {readable_size(max_bytes)} upload limit.")
                temporary.write(chunk)
        location = api_support.render_manager.artifact_store.persist_file(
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
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_asset_id = parse_asset_id(asset_id)
    asset = next((item for item in project.assets if item.id == canonical_asset_id), None)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if not asset_location_is_owned(asset.location, project.id, asset.id):
        raise HTTPException(status_code=404, detail="Asset not found")
    try:
        api_support.render_manager.artifact_store.delete(asset.location)
    except Exception as error:
        raise HTTPException(status_code=502, detail="Artifact storage could not delete the asset") from error
    project.assets = [item for item in project.assets if item.id != canonical_asset_id]
    project.updated_at = datetime.now(timezone.utc)
    save_project(project)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


