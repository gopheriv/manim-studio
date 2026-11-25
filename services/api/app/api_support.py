"""Process-wide services and request helpers shared by the API routers.

Routers read ``render_manager`` through this module at call time so tests can swap it.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit
from uuid import UUID

from fastapi import HTTPException

from .account_context import account_id
from .engine import get_engine
from .rendering import RenderManager
from .storage import data_root, get_project

render_manager = RenderManager()
# AI pipeline runs (storyboard -> render -> review) run off the request thread; each holds one render at a time.
pipeline_executor = ThreadPoolExecutor(max_workers=max(1, int(os.environ.get("MANIM_STUDIO_PIPELINE_WORKERS", "") or 2)),
                                       thread_name_prefix="m2m-pipeline")
animation_engine = get_engine()


def readable_size(size_bytes: int) -> str:
    for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if size_bytes >= scale:
            return f"{size_bytes / scale:.3g} {unit}"
    return f"{size_bytes} bytes"


def parse_project_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Project not found") from error


def parse_render_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Render job not found") from error


def parse_scene_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Scene not found") from error


def parse_asset_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Asset not found") from error


def parse_saved_component_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Saved component not found") from error


def require_scene_access(project_id: str | None, scene_id: str | None) -> None:
    if account_id.get() is None or project_id in {None, "unsaved"} or project_id.startswith("new:"):
        return  # The caller supplied the entire unsaved draft and no stored project is referenced.
    project = get_project(parse_project_id(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if scene_id is not None and not any(scene.id == scene_id for scene in project.scenes):
        raise HTTPException(status_code=404, detail="Scene not found")


def asset_location_is_owned(location: str, project_id: str, asset_id: str) -> bool:
    if location.startswith("s3://"):
        parsed = urlsplit(location)
        key_parts = unquote(parsed.path.lstrip("/")).split("/")
        return parsed.scheme == "s3" and len(key_parts) >= 5 and key_parts[-5:-1] == ["projects", project_id, "assets", asset_id]
    path = render_manager.artifact_store.local_path(location)
    if path is None:
        return False
    expected_root = (data_root() / "projects" / project_id / "assets" / asset_id).resolve()
    return path.is_relative_to(expected_root) and path != expected_root


