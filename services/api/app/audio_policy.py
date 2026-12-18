"""The ordinary host decoder is available only in a trusted local workspace."""
from __future__ import annotations

from typing import Any

from .account_context import account_id, hosted_mode
from .config import get_settings

AUDIO_PROCESSING_UNAVAILABLE = (
    "Server-side audio processing is disabled in hosted or isolated workspaces. Use a trusted local workspace for audio."
)
AUDIO_RENDER_UNAVAILABLE = (
    "Audio export is disabled in hosted or isolated workspaces. Mute or remove audio clips to export a silent MP4."
)


def audio_processing_blocked(*, owner_id: str | None = None) -> bool:
    """The persisted owner protects recovered jobs even if no browser context or hosted mode remains."""
    if owner_id is not None or account_id.get() is not None or hosted_mode():
        return True
    settings = get_settings()
    return settings.hosted.renderer_role or settings.render.sandbox_mode in {"required", "1", "true"}


def render_audio_blocked(tracks: Any, *, owner_id: str | None = None) -> bool:
    # This examines metadata only. Trust an explicit JSON boolean mute, not a malformed or
    # coerced value. Muted clips already contribute neither audio nor captions to an export.
    if not tracks or not audio_processing_blocked(owner_id=owner_id):
        return False
    return not isinstance(tracks, list) or any(not isinstance(clip, dict) or clip.get("muted") is not True for clip in tracks)
