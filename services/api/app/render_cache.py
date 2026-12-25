"""Process-safe publication and validation of native preview artifacts."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from uuid import uuid4

from .process_lock import cache_lock
from .render_identity import ArtifactManifest, RenderIdentity, VideoVerification


class _VerifiedBytes:
    """Small process-local LRU of immutable snapshots; no cache or file I/O while holding its lock."""

    def __init__(self, *, max_bytes: int, item_limit: int, max_entries: int) -> None:
        self.item_limit = min(item_limit, max_bytes)
        self._max_bytes = max_bytes
        self._max_entries = max_entries
        self._size = 0
        self._items: OrderedDict[Path, tuple[tuple[int, ...], bytes, tuple[bytes, ...], int]] = OrderedDict()
        self._lock = Lock()

    def get(self, path: Path, stamp: tuple[int, ...], provenance: bytes) -> tuple[bytes, ...] | None:
        with self._lock:
            old = self._items.get(path)
            if old is None or old[0] != stamp or old[1] != provenance:
                return None
            self._items.move_to_end(path)
            return old[2]

    def put(self, path: Path, stamp: tuple[int, ...], provenance: bytes, blocks: tuple[bytes, ...]) -> None:
        size = sum(map(len, blocks))
        with self._lock:
            old = self._items.pop(path, None)
            if old is not None:
                self._size -= old[3]
            self._items[path] = (stamp, provenance, blocks, size)
            self._size += size
            while self._size > self._max_bytes or len(self._items) > self._max_entries:
                self._size -= self._items.popitem(last=False)[1][3]


# Large files retain streaming verification; no unbounded allocation from a manifest or unlimited tenants.
_verified_bytes = _VerifiedBytes(max_bytes=32 << 20, item_limit=8 << 20, max_entries=16)


def _file_id(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (*_file_id(info), info.st_ctime_ns)


def _regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _snapshot_digest(blocks: tuple[bytes, ...]) -> str:
    digest = hashlib.sha256()
    for block in blocks:
        digest.update(block)
    return digest.hexdigest()


def _verified_video(path: Path, verification: VideoVerification, provenance: bytes) -> bool:
    # UUID publication plus the caller's per-entry lock protects cooperating writers, not arbitrary
    # changes to a mutable file. Metadata alone is never sufficient to return verified bytes.
    before = path.lstat()
    if not _regular(before) or before.st_size != verification.size_bytes:
        return False
    key = path.absolute()  # Includes the tenant cache directory, not just a content hash.
    snapshot: tuple[bytes, ...] | None = None
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not _regular(opened) or _file_id(opened) != _file_id(before):
            return False
        stamp = _stamp(opened)
        if 0 < opened.st_size <= _verified_bytes.item_limit and opened.st_ino:
            # Compare bounded blocks. A full-size allocation on every warm lookup is slower
            # than SHA on some systems; the hot path holds at most one extra block per read.
            old = _verified_bytes.get(key, stamp, provenance)
            fresh: list[bytes] = []
            block_size = 256 << 10
            for index, offset in enumerate(range(0, opened.st_size, block_size)):
                n = min(block_size, opened.st_size - offset)
                block = stream.read(n)
                if len(block) != n:
                    return False
                if old is None:
                    fresh.append(block)
                elif block != old[index]:  # C-level exact bytes equality, not a sample or a stat-only hit.
                    return False
            if stream.read(1):
                return False
            if old is None:
                snapshot = tuple(fresh)
                if _snapshot_digest(snapshot) != verification.sha256:
                    return False
        elif hashlib.file_digest(stream, "sha256").hexdigest() != verification.sha256:
            return False
        # Windows path stat and handle stat may expose different ctime semantics. Compare each
        # with itself, and check that the resolved name still refers to this open file.
        after = path.lstat()
        if not _regular(after) or _stamp(after) != _stamp(before) or _stamp(os.fstat(stream.fileno())) != stamp:
            return False
    if snapshot is not None:
        _verified_bytes.put(key, stamp, provenance, snapshot)
    return True


def cached_artifact_with_verification(entry: Path, identity: RenderIdentity) -> tuple[Path, VideoVerification] | None:
    if not identity.environment.cacheable:
        return None
    try:
        manifest_path = entry / "manifest.json"
        if entry.is_symlink() or entry.is_junction() or not _regular(manifest_path.lstat()):
            return None
        raw = manifest_path.read_bytes()
        manifest = ArtifactManifest.model_validate_json(raw)
        if not manifest.environment_stable or not manifest.verification.decoded or manifest.identity != identity:
            return None
        if not re.fullmatch(r"output-[0-9a-f]{32}\.mp4", manifest.artifact):
            return None
        video = entry / manifest.artifact
        # The exact manifest (including renderer/owner provenance, profile and advertised checksum)
        # scopes digest reuse. No remote/hosted authentication or sandbox boundary is changed here.
        if not _verified_video(video, manifest.verification, hashlib.sha256(raw).digest()):
            return None
        if not _regular(manifest_path.lstat()) or manifest_path.read_bytes() != raw:
            return None
        return video, manifest.verification
    except (OSError, ValueError):
        return None


def cached_artifact(entry: Path, identity: RenderIdentity) -> Path | None:
    hit = cached_artifact_with_verification(entry, identity)
    return hit[0] if hit is not None else None


def atomic_json(path: Path, payload: bytes) -> None:
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(payload)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _entry_bytes(entry: Path) -> int:
    total = 0
    for item in entry.iterdir():
        try:
            total += item.stat().st_size
        except OSError:  # Removed meanwhile.
            continue
    return total


def prune_cache(root: Path, keep: Path, max_entries: int = 8, *, max_bytes: int | None = None) -> None:
    """Remove the entries that were not used for the longest time, never ``keep`` or one that is in use."""
    candidates = []
    for entry in root.iterdir():
        try:
            if re.fullmatch(r"[0-9a-f]{64}", entry.name) and entry.is_dir() and not entry.is_symlink():
                candidates.append((entry.stat().st_mtime, entry))
        except FileNotFoundError:
            continue
    entries = [entry for _, entry in sorted(candidates, reverse=True)]
    retained, size = 1, _entry_bytes(keep) if max_bytes is not None and keep.is_dir() else 0
    for entry in entries:
        if entry == keep:
            continue
        if retained < max_entries:
            try:
                size += _entry_bytes(entry) if max_bytes is not None else 0
            except FileNotFoundError:
                continue
            if max_bytes is None or size <= max_bytes:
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
