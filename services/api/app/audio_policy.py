"""The ordinary host decoder is available only in a trusted local workspace."""
from __future__ import annotations

from contextlib import nullcontext
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .account_context import account_id, hosted_mode
from .config import get_settings
from .db import session_scope
from .models import ProjectRecord

AUDIO_PROCESSING_UNAVAILABLE = (
    "Server-side audio processing is disabled here. For audio, use a trusted local project that isn't attached to a hosted account."
)
AUDIO_RENDER_UNAVAILABLE = (
    "Audio export is disabled for this project. Mute or remove audio clips to export a silent MP4."
)


def audio_processing_blocked(*, owner_id: str | None = None) -> bool:
    """The persisted owner protects recovered jobs even if no browser context or hosted mode remains."""
    if owner_id is not None or account_id.get() is not None or hosted_mode():
        return True
    settings = get_settings()
    return settings.hosted.renderer_role or settings.render.sandbox_mode in {"required", "1", "true"}


def project_audio_is_account_owned(*project_ids: object, session: Session | None = None) -> bool:
    """Read only persisted ownership, before viewing any asset metadata or media."""
    identifiers = {value for value in project_ids if isinstance(value, str) and value}
    if not identifiers:
        return False
    query = select(ProjectRecord.owner_id).where(ProjectRecord.id.in_(identifiers), ProjectRecord.owner_id.is_not(None)).limit(1)
    with (session_scope() if session is None else nullcontext(session)) as current:
        return current.scalar(query) is not None


def render_audio_blocked(tracks: Any, *, owner_id: str | None = None, project_ids: tuple[object, ...] = (),
                         session: Session | None = None) -> bool:
    # This examines metadata only. Trust an explicit JSON boolean mute, not a malformed or
    # coerced value. Muted clips already contribute neither audio nor captions to an export.
    if not tracks:
        return False
    audible = not isinstance(tracks, list) or any(not isinstance(clip, dict) or clip.get("muted") is not True for clip in tracks)
    return audible and (audio_processing_blocked(owner_id=owner_id) or project_audio_is_account_owned(*project_ids, session=session))


def recorded_audio_blocked(metadata: dict[str, Any], *, owner_id: str | None, project_id: str | None,
                           session: Session | None = None) -> bool:
    # Local and remote jobs may carry legacy project metadata as well as the current FK.
    return render_audio_blocked(
        metadata.get("audioTracks"), owner_id=owner_id,
        project_ids=(project_id, metadata.get("projectId")), session=session,
    )
