"""Finished work of earlier renders that a new job of the same account may use instead of drawing it again.

Three layers, from the most to the least complete: a published MP4 whose picture, sound and captions are all the same;
the verified silent MP4 of the same picture; and single animations of earlier drafts of the same scene. Everything is
looked up by content identity and checked byte for byte, so a changed or damaged file is drawn again."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..models import RenderJobRecord
from ..native_progress import OPTIONS_FILE
from ..process_lock import cache_lock
from ..render_cache import atomic_json, cached_artifact_with_verification, prune_cache
from ..render_identity import ArtifactManifest, RenderIdentity, RenderLayers, VideoVerification, canonical_hash, content_hash
from ..storage import data_root
from ..visual.contract import VisualReport

if TYPE_CHECKING:
    from .manager import RenderManager

_logger = logging.getLogger(__name__)
VISUALS, PARTIALS = "visuals", "partials"
CACHE_FOLDERS = ("previews", VISUALS, PARTIALS)  # Each holds one folder per account; see retention.py.
MAX_ENTRIES = 8
MAX_BYTES = 2 * 1024 ** 3
_LOCK_SECONDS = 5.0
_RECENT_JOBS = 10
_LABELS = re.compile(r"labels-([0-9a-f]{32})\.json")


@dataclass
class Finished:
    """A verified video of an earlier render, already copied into the new job's folder."""

    verification: VideoVerification
    report: VisualReport
    metadata: dict[str, Any] = field(default_factory=dict)
    subtitles: dict[str, Path] = field(default_factory=dict)


def account_folder(name: str, owner: str | None) -> Path:
    root = data_root() / name
    if owner is not None:
        root /= owner
    root.mkdir(parents=True, exist_ok=True)
    return root


def load_visual(identity: RenderIdentity, owner: str | None, output: Path) -> Finished | None:
    """Copy the silent video of this exact picture to ``output`` with its label trace beside it."""
    visual = identity.visual()
    if not visual.environment.cacheable:
        return None
    root, key = account_folder(VISUALS, owner), visual.cache_key()
    entry = root / key
    try:
        with cache_lock(root, key, _LOCK_SECONDS) as acquired:
            hit = cached_artifact_with_verification(entry, visual) if acquired and entry.is_dir() else None
            if hit is None:
                return None
            video, verification = hit
            manifest = ArtifactManifest.model_validate_json((entry / "manifest.json").read_bytes())
            if manifest.visual_report is None:
                return None
            shutil.copyfile(video, output)
            if content_hash(output) != verification.sha256:
                raise ValueError("The copied video differs from the cached one.")
            for labels in entry.glob("labels-*.json"):
                name, raw = _LABELS.fullmatch(labels.name), labels.read_bytes()
                if name is not None and hashlib.sha256(raw).hexdigest()[:32] == name[1]:
                    atomic_json(output.with_name("native-labels.json"), raw)
            entry.touch()
            return Finished(verification, manifest.visual_report)
    except (OSError, ValueError) as error:
        _logger.warning("A cached video could not be used (%s); the scene is drawn again.", type(error).__name__)
        output.unlink(missing_ok=True)
        return None


def store_visual(manifest: ArtifactManifest, owner: str | None, video: Path, labels: Path) -> None:
    """Keep the silent video of a finished render. Failing to keep it never fails the render."""
    identity = manifest.identity.visual()
    if not identity.environment.cacheable or not manifest.environment_stable or manifest.visual_report is None:
        return
    root, key = account_folder(VISUALS, owner), identity.cache_key()
    entry = root / key
    try:
        with cache_lock(root, key, _LOCK_SECONDS) as acquired:
            if not acquired:
                return
            entry.mkdir(exist_ok=True)
            for earlier in (*entry.glob("output-*.mp4"), *entry.glob("labels-*.json")):
                earlier.unlink(missing_ok=True)
            # The name is the start of the digest: a video that stops matching its manifest is rejected when read.
            target = entry / f"output-{manifest.verification.sha256[:32]}.mp4"
            shutil.copyfile(video, target)
            if labels.is_file():
                raw = labels.read_bytes()
                # Checked against its name when read. (atomic_json's longer temporary name can exceed Windows' path limit.)
                (entry / f"labels-{hashlib.sha256(raw).hexdigest()[:32]}.json").write_bytes(raw)
            kept = manifest.model_copy(update={"identity": identity, "artifact": target.name, "layers": None})
            atomic_json(entry / "manifest.json", kept.model_dump_json(by_alias=True, indent=2).encode())
        prune_cache(root, entry, MAX_ENTRIES, max_bytes=MAX_BYTES)
    except OSError as error:
        _logger.warning("The finished video could not be kept for reuse (%s).", type(error).__name__)


def forget_project(owner: str | None, project_id: str) -> None:
    """Remove the cached videos of a deleted project instead of waiting until newer ones push them out."""
    root = data_root() / VISUALS
    if owner is not None:
        root /= owner
    for path in root.glob("*/manifest.json"):
        try:
            if ArtifactManifest.model_validate_json(path.read_bytes()).project_id != project_id:
                continue
            with cache_lock(root, path.parent.name, 1) as acquired:
                if acquired and path.parent.resolve().parent == root.resolve():
                    shutil.rmtree(path.parent)
        except (OSError, ValueError) as error:
            _logger.warning("A cached video of a deleted project could not be removed (%s).", type(error).__name__)


def load_composition(manager: RenderManager, job_id: str, layers: RenderLayers, output: Path) -> Finished | None:
    """Copy the published MP4 and captions of a recent render of this scene whose every input is the same."""
    from .. import rendering as rendering_pkg

    with rendering_pkg.session_scope() as session:
        current = session.get(RenderJobRecord, job_id)
        if current is None:
            return None
        same = (RenderJobRecord.owner_id == current.owner_id, RenderJobRecord.project_id == current.project_id)
        rows = session.scalars(select(RenderJobRecord).where(
            *same, RenderJobRecord.status == "succeeded", RenderJobRecord.id != job_id,
        ).order_by(RenderJobRecord.created_at.desc()).limit(_RECENT_JOBS)).all()
        earlier = [dict(row.request_data or {}) for row in rows]
    for metadata in earlier:
        try:
            manifest = ArtifactManifest.model_validate(metadata.get("manifest") or {})
        except ValueError:
            continue
        if (manifest.layers is None or manifest.layers.composition != layers.composition or not manifest.environment_stable
                or manifest.renderer is not None or manifest.visual_report is None):
            continue
        subtitles = {}
        try:
            _fetch(manager, manifest.artifact, output)
            if content_hash(output) != manifest.verification.sha256:
                raise ValueError("The published video changed.")
            for extension, location in (metadata.get("subtitleLocations") or {}).items():
                subtitles[extension] = output.with_name(f"subtitles.{extension}")
                _fetch(manager, location, subtitles[extension])
        except Exception as error:  # Deleted, moved or unreachable: the next candidate, or a normal render.
            _logger.info("A published video could not be reused (%s).", type(error).__name__)
            for path in (output, *subtitles.values()):
                path.unlink(missing_ok=True)
            continue
        extra = {name: metadata[name] for name in ("hasAudio", "audioHoldSeconds") if name in metadata}
        return Finished(manifest.verification, manifest.visual_report, extra, subtitles)
    return None


def _fetch(manager: RenderManager, location: str, target: Path) -> None:
    body = manager.artifact_store.open(location)
    try:
        with target.open("wb") as out:
            shutil.copyfileobj(body, out, 1024 * 1024)
    finally:
        body.close()


def keeps_animations(metadata: dict[str, Any], renderer: str, *, sandboxed: bool) -> bool:
    """Only drafts a person is iterating on reuse single animations. Production exports and the renders that judge an
    AI candidate always draw every frame."""
    return (renderer == "cairo" and not sandboxed and not metadata.get("forceRerender")
            and (metadata.get("renderProfile") or {}).get("quality") == "preview"
            and not any(metadata.get(name) for name in ("productionExport", "pipelineRunId", "renderBudgetSeconds")))


def write_options(media_dir: Path, folder: Path | None, formulas: str = "latex", frames: list[int] | None = None) -> None:
    """Tell the launcher in the render process where the earlier animations are, who typesets formulas and which part
    of the scene to draw (its first frame and the one after its last)."""
    options = {"partialDirectory": str(folder.resolve())} if folder is not None else {}
    if formulas != "latex":
        options["formulas"] = formulas
    if frames is not None:
        options["frames"] = frames
    if options:
        atomic_json(media_dir / OPTIONS_FILE, json.dumps(options).encode())


@contextmanager
def kept_animations(identity: RenderIdentity, owner: str | None, scope: tuple[str | None, str | None]) -> Iterator[Path | None]:
    """The folder with this scene's earlier animations, held until the render ends. Another render of the same scene
    that runs at the same time gets None and draws everything itself."""
    if not identity.environment.cacheable:
        yield None
        return
    root = account_folder(PARTIALS, owner)
    # Whole animations are the same in a render of a part of the scene; cut ones have names of their own.
    profile = {name: value for name, value in identity.render_profile.items() if name != "frames"}
    key = canonical_hash({"scope": scope, "compiler": identity.compiler_version, "profile": profile,
                          "environment": identity.environment.model_dump(mode="json", by_alias=True)})
    folder = root / key
    if "{" in str(folder):  # Manim treats the folder as a template.
        yield None
        return
    with cache_lock(root, key, 0) as acquired:
        if acquired:
            folder.mkdir(exist_ok=True)
        yield folder if acquired else None
        if acquired:
            folder.touch()
    if acquired:
        prune_cache(root, folder, MAX_ENTRIES, max_bytes=MAX_BYTES)
