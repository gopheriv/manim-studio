"""Process-safe publication and validation of native preview artifacts."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from uuid import uuid4

from .process_lock import cache_lock
from .render_identity import ArtifactManifest, RenderIdentity, content_hash


def cached_artifact(entry: Path, identity: RenderIdentity) -> Path | None:
    if not identity.environment.cacheable:
        return None
    try:
        manifest = ArtifactManifest.model_validate_json((entry / "manifest.json").read_bytes())
        if not manifest.environment_stable or not manifest.verification.decoded or manifest.identity != identity:
            return None
        if not re.fullmatch(r"output-[0-9a-f]{32}\.mp4", manifest.artifact):
            return None
        video = entry / manifest.artifact
        if video.is_symlink() or video.stat().st_size != manifest.verification.size_bytes:
            return None
        return video if content_hash(video) == manifest.verification.sha256 else None
    except (OSError, ValueError):
        return None


def atomic_json(path: Path, payload: bytes) -> None:
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(payload)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def prune_cache(root: Path, keep: Path, max_entries: int = 8) -> None:
    candidates = []
    for entry in root.iterdir():
        try:
            if re.fullmatch(r"[0-9a-f]{64}", entry.name) and entry.is_dir() and not entry.is_symlink():
                candidates.append((entry.stat().st_mtime, entry))
        except FileNotFoundError:
            continue
    entries = [entry for _, entry in sorted(candidates, reverse=True)]
    retained = 1
    for entry in entries:
        if entry == keep:
            continue
        if retained < max_entries:
            retained += 1
            continue
        with cache_lock(root, entry.name, 0) as acquired:
            if acquired:
                # All entries are generated SHA-256 directories under this root.
                resolved = entry.resolve()
                if resolved.parent == root.resolve() and not entry.is_symlink():
                    try:
                        shutil.rmtree(resolved)
                    except OSError:
                        # Another process may already have pruned the entry.
                        continue
