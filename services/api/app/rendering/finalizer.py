"""Shared post-render finalization for local and remote (private/Colab) renders.

Both the local supervised Manim runner and the remote follower hand the verified silent MP4 to this module. It
materializes the project's owned audio assets, muxes them with FFmpeg (holding the final frame when narration outlasts
the animation), re-verifies the changed MP4, writes synchronized SRT/WebVTT captions, and describes what the publisher
must persist through the ArtifactStore. Local and remote renders therefore produce identical audio and caption output.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TextIO

from ..audio_policy import AUDIO_RENDER_UNAVAILABLE, audio_processing_blocked
from ..models import ProjectRecord
from ..render_identity import VideoVerification, canonical_hash, content_hash, renderer_environment
from ..schemas import AudioClip, ProjectAsset
from ..services.audio import MuxResult, build_subtitles, mux_audio_tracks

if TYPE_CHECKING:
    from .manager import RenderManager

SubtitleFormat = Literal["srt", "vtt"]
SUBTITLE_FORMATS: tuple[SubtitleFormat, ...] = ("srt", "vtt")
SUBTITLE_MEDIA_TYPES: dict[str, str] = {"srt": "text/plain; charset=utf-8", "vtt": "text/vtt; charset=utf-8"}
AUDIO_INPUTS_DIR = "audio_inputs"


class AudioFinalizationError(RuntimeError):
    """Audio tracks were requested but could not be materialized or muxed; the message is shown to the user."""


@dataclass
class FinalizedMedia:
    """What finalization changed about the output and what the publisher must persist."""

    has_audio: bool = False
    subtitles: dict[str, Path] = field(default_factory=dict)
    verification: VideoVerification | None = None
    asset_hashes: dict[str, str] = field(default_factory=dict)
    mux: MuxResult | None = None

    def extra_metadata(self) -> dict[str, Any] | None:
        metadata: dict[str, Any] = {}
        if self.has_audio:
            metadata["hasAudio"] = True
        if self.subtitles:
            metadata["hasSubtitles"] = True
        if self.mux is not None and self.mux.extended:
            metadata["audioHoldSeconds"] = self.mux.held_seconds
        return metadata or None


def audio_clips_from_metadata(metadata: dict[str, Any]) -> list[AudioClip]:
    """The job's audible clips (muted clips neither play nor caption)."""
    raw = metadata.get("audioTracks") or []
    return [clip for clip in (AudioClip.model_validate(item) for item in raw) if not clip.muted]


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg", path=renderer_environment().get("PATH")) is not None


class RenderFinalizer:
    def __init__(self, manager: RenderManager) -> None:
        self.manager = manager

    def audio_inputs_dir(self, job_id: str) -> Path:
        return self.manager._job_dir(job_id) / AUDIO_INPUTS_DIR

    def materialize_audio(
        self,
        project_id: str | None,
        clips: list[AudioClip],
        dest_dir: Path,
    ) -> tuple[list[tuple[AudioClip, Path]], dict[str, str]]:
        """Copy project-owned audio assets into ``dest_dir`` and return them with deterministic content hashes."""
        if not clips:
            return [], {}
        if audio_processing_blocked():
            raise AudioFinalizationError(AUDIO_RENDER_UNAVAILABLE)
        if not project_id:
            raise AudioFinalizationError("Audio tracks require a saved project with uploaded audio assets.")
        from .. import rendering as rendering_pkg
        from ..api_support import asset_location_is_owned

        with rendering_pkg.session_scope() as session:
            record = session.get(ProjectRecord, project_id)
            if record is not None and record.owner_id is not None:
                raise AudioFinalizationError(AUDIO_RENDER_UNAVAILABLE)
            raw_assets = (record.document or {}).get("assets", []) if record is not None else []
        assets_by_id = {
            asset.id: asset
            for raw in raw_assets
            for asset in [ProjectAsset.model_validate(raw)]
            if asset_location_is_owned(asset.location, project_id, asset.id)
        }
        dest_dir.mkdir(parents=True, exist_ok=True)
        store = self.manager.artifact_store
        materialized: list[tuple[AudioClip, Path]] = []
        hashes: dict[str, str] = {}
        cached_assets: dict[str, tuple[Path, str]] = {}
        for index, clip in enumerate(clips):
            asset = assets_by_id.get(clip.asset_id)
            if asset is None:
                raise AudioFinalizationError(f"Audio asset '{clip.asset_id}' was not found in this project.")
            if asset.id not in cached_assets:
                suffix = Path(asset.name).suffix or ".audio"
                local_source = store.local_path(asset.location)
                target = dest_dir / f"clip-{index}{suffix}"
                if local_source is not None and local_source.is_file():
                    shutil.copy2(local_source, target)
                else:
                    body = store.open(asset.location)
                    try:
                        with target.open("wb") as out:
                            while chunk := body.read(1024 * 1024):
                                out.write(chunk)
                    finally:
                        body.close()
                cached_assets[asset.id] = (target, content_hash(target))
            target, digest = cached_assets[asset.id]
            hashes[f"audio:{clip.id}"] = canonical_hash({
                "assetSha256": digest,
                "clip": clip.model_dump(mode="json", by_alias=True),
            })
            materialized.append((clip, target))
        return materialized, hashes

    def finalize(
        self,
        *,
        job_dir: Path,
        output_path: Path,
        clips: list[AudioClip],
        materialized: list[tuple[AudioClip, Path]],
        timeout: float,
        verify_timeout: float,
        log: TextIO | None = None,
    ) -> FinalizedMedia:
        """Mux audio into ``output_path`` in place, re-verify it when it changed, and write captions."""
        from .. import rendering as rendering_pkg

        media = FinalizedMedia()
        if materialized:
            if audio_processing_blocked():
                raise AudioFinalizationError(AUDIO_RENDER_UNAVAILABLE)
            if log is not None:
                log.write(f"\nMuxing {len(materialized)} audio track(s) into output.mp4...\n")
                log.flush()
            muxed_path = job_dir / "output-muxed.mp4"
            try:
                media.mux = mux_audio_tracks(output_path, materialized, muxed_path, timeout=timeout)
            except Exception:
                muxed_path.unlink(missing_ok=True)
                raise
            muxed_path.replace(output_path)
            media.has_audio = True
            if log is not None and media.mux.extended:
                log.write(f"Held the final frame for {media.mux.held_seconds:.3f}s so the narration is not cut off.\n")
                log.flush()
            media.verification = rendering_pkg.verify_video(output_path, verify_timeout)
        if any(clip.caption_text and clip.caption_text.strip() for clip in clips):
            for ext in SUBTITLE_FORMATS:
                path = job_dir / f"subtitles.{ext}"
                captions = build_subtitles(clips, ext, source_seconds=media.mux.source_seconds if media.mux else None)
                path.write_text(captions, encoding="utf-8")
                media.subtitles[ext] = path
        return media
