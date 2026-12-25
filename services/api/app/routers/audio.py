"""Audio capabilities, voiceover TTS synthesis, and audio waveform probing."""
from __future__ import annotations

import re
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, status

from .. import api_support
from ..account_context import account_id
from ..account_quotas import ensure_storage_space
from ..api_support import asset_location_is_owned, parse_asset_id, parse_project_id
from ..audio_policy import AUDIO_PROCESSING_UNAVAILABLE, audio_processing_blocked, project_audio_is_account_owned
from ..db import session_scope
from ..schemas import (
    AudioClip,
    AudioProbeResponse,
    ProjectAsset,
    TtsSynthesizeRequest,
    TtsSynthesizeResponse,
)
from ..services.assets import max_asset_bytes as _max_asset_bytes
from ..services.audio import (
    MAX_WAVEFORM_BARS,
    AudioServiceError,
    list_tts_capabilities,
    probe_audio_file,
    synthesize_speech,
)
from ..storage import edit_project_assets, get_project

router = APIRouter()


def _safe_voiceover_filename(label: str, extension: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", label.strip()).strip("-").lower()[:48] or "voiceover"
    return f"{slug}-{uuid4().hex[:6]}{extension}"


@router.get("/api/audio/capabilities")
def audio_capabilities() -> dict[str, object]:
    """Report available TTS voiceover engines, voices, and FFmpeg support."""
    return list_tts_capabilities()


@router.post("/api/projects/{project_id}/audio/tts", response_model=TtsSynthesizeResponse, status_code=status.HTTP_201_CREATED)
def synthesize_project_voiceover(project_id: str, request: TtsSynthesizeRequest) -> TtsSynthesizeResponse:
    if audio_processing_blocked():
        raise HTTPException(status_code=403, detail=AUDIO_PROCESSING_UNAVAILABLE)
    canonical_id = parse_project_id(project_id)
    if project_audio_is_account_owned(canonical_id):
        raise HTTPException(status_code=403, detail=AUDIO_PROCESSING_UNAVAILABLE)
    project = get_project(canonical_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if owner := account_id.get():
        with session_scope() as session:
            ensure_storage_space(session, owner, 1)

    store = api_support.render_manager.artifact_store
    asset_id = str(uuid4())
    location: str | None = None
    label = (request.label or "").strip() or (request.text[:48].rstrip() + ("…" if len(request.text) > 48 else ""))

    with tempfile.TemporaryDirectory(prefix="manim-studio-tts-") as tmp_dir:
        try:
            audio_path, media_type, resolved_provider = synthesize_speech(
                request.text,
                provider=request.provider,
                voice=request.voice,
                speed=request.speed,
                dest_dir=Path(tmp_dir),
            )
            probe_data = probe_audio_file(audio_path)
            size_bytes = audio_path.stat().st_size
            if size_bytes > _max_asset_bytes():
                raise HTTPException(status_code=413, detail="Generated voiceover exceeds the asset upload limit.")
            filename = _safe_voiceover_filename(label, audio_path.suffix or ".wav")
            with edit_project_assets(canonical_id, size_bytes) as assets:
                location = store.persist_file(audio_path, f"projects/{canonical_id}/assets/{asset_id}/{filename}", media_type)
                asset = ProjectAsset(
                    id=asset_id,
                    name=filename,
                    mediaType=media_type,
                    location=location,
                    sizeBytes=size_bytes,
                )
                assets.append(asset)
        except HTTPException:
            raise
        except AudioServiceError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except LookupError as error:
            raise HTTPException(status_code=404, detail="Project not found") from error
        except Exception as error:
            if location is not None:
                with suppress(Exception):
                    store.delete(location)
            raise HTTPException(status_code=502, detail="Could not store generated voiceover asset.") from error

    probe = AudioProbeResponse.model_validate(probe_data)
    clip = AudioClip(
        label=label,
        kind=request.kind,
        assetId=asset.id,
        start=request.start,
        trimStart=0.0,
        duration=probe.duration,
        volume=request.volume,
        fadeIn=0.0,
        fadeOut=0.0,
        muted=False,
        captionText=request.text,
    )
    return TtsSynthesizeResponse(asset=asset, probe=probe, clip=clip, provider=resolved_provider)


@router.get("/api/projects/{project_id}/assets/{asset_id}/probe", response_model=AudioProbeResponse)
def probe_project_audio_asset(
    project_id: str, asset_id: str, bars: Annotated[int, Query(ge=8, le=MAX_WAVEFORM_BARS)] = 48
) -> AudioProbeResponse:
    if audio_processing_blocked():
        raise HTTPException(status_code=403, detail=AUDIO_PROCESSING_UNAVAILABLE)
    canonical_id = parse_project_id(project_id)
    if project_audio_is_account_owned(canonical_id):
        raise HTTPException(status_code=403, detail=AUDIO_PROCESSING_UNAVAILABLE)
    project = get_project(canonical_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    canonical_asset_id = parse_asset_id(asset_id)
    asset = next((item for item in project.assets if item.id == canonical_asset_id), None)
    if asset is None or not asset_location_is_owned(asset.location, canonical_id, asset.id):
        raise HTTPException(status_code=404, detail="Asset not found")

    store = api_support.render_manager.artifact_store
    local_path = store.local_path(asset.location)
    try:
        if local_path is not None:
            if not local_path.is_file():
                raise HTTPException(status_code=404, detail="Asset file not found")
            return AudioProbeResponse.model_validate(probe_audio_file(local_path, bars=bars))
        with tempfile.TemporaryDirectory(prefix="manim-studio-probe-") as tmp_dir:
            temp_file = Path(tmp_dir) / (Path(asset.name).name or "audio")
            body = store.open(asset.location)
            try:
                with temp_file.open("wb") as out:
                    while chunk := body.read(1024 * 1024):
                        out.write(chunk)
            finally:
                body.close()
            return AudioProbeResponse.model_validate(probe_audio_file(temp_file, bars=bars))
    except HTTPException:
        raise
    except AudioServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=404, detail="Asset file not found") from error
