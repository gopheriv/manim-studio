"""Project ID validation, asset MIME normalization, and stored asset cleanup helpers."""
from __future__ import annotations

import mimetypes
import re
from collections.abc import Callable
from uuid import UUID

from .. import api_support
from ..account_context import account_id
from ..api_support import asset_location_is_owned
from ..config import get_settings
from ..errors import ValidationFailedError
from ..rendering.reuse import forget_project
from ..schemas import ProjectDocument

_MIME_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def require_canonical_uuid(value: str, label: str) -> str:
    try:
        canonical = str(UUID(value))
    except ValueError as error:
        raise ValidationFailedError(f"{label} must be a valid UUID.") from error
    if value != canonical:
        raise ValidationFailedError(f"{label} must be a canonical lowercase UUID.")
    return canonical


def validate_project_ids(project: ProjectDocument) -> None:
    require_canonical_uuid(project.id, "Project ID")
    if project.active_scene_id is not None:
        require_canonical_uuid(project.active_scene_id, "Active scene ID")
    for scene in project.scenes:
        require_canonical_uuid(scene.id, "Scene ID")


def max_asset_bytes() -> int:
    return get_settings().hosted.max_asset_bytes


def normalize_media_type(content_type: str | None, filename: str) -> str:
    for raw in (content_type, mimetypes.guess_type(filename)[0]):
        if not raw or _CONTROL_CHARS_RE.search(raw):
            continue
        candidate = raw.split(";", 1)[0].strip().lower()
        if len(candidate) <= 120 and _MIME_TYPE_RE.fullmatch(candidate):
            return candidate
    return "application/octet-stream"


def remove_project_files(project_id: str) -> Callable[[ProjectDocument], None]:
    """Delete a project's uploaded files from the artifact store, only those stored under this project."""

    def remove_assets(project: ProjectDocument) -> None:
        for asset in project.assets:
            if asset_location_is_owned(asset.location, project_id, asset.id):
                api_support.render_manager.artifact_store.delete(asset.location)
        forget_project(account_id.get(), project_id)

    return remove_assets
