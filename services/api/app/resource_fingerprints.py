"""Content digests with native change detection for large renderer resources."""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path


def content_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=1)
def _windows_api():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    class FileBasicInfo(ctypes.Structure):
        _fields_ = [
            ("creation", ctypes.c_longlong), ("access", ctypes.c_longlong),
            ("written", ctypes.c_longlong), ("changed", ctypes.c_longlong),
            ("attributes", wintypes.DWORD),
        ]
    signatures = {
        "GetFileInformationByHandleEx": ([wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
        "FindFirstChangeNotificationW": ([wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
        "FindNextChangeNotification": ([wintypes.HANDLE], wintypes.BOOL),
        "FindCloseChangeNotification": ([wintypes.HANDLE], wintypes.BOOL),
        "WaitForSingleObject": ([wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = arguments, result
    return kernel, FileBasicInfo


def _resource_stamp(path: Path) -> tuple[int, int, int, int, int]:
    stat = path.stat()
    changed = stat.st_ctime_ns
    if os.name == "nt":
        import ctypes
        import msvcrt

        kernel, information_type = _windows_api()
        with path.open("rb") as stream:
            information = information_type()
            if not kernel.GetFileInformationByHandleEx(msvcrt.get_osfhandle(stream.fileno()), 0,
                                                       ctypes.byref(information), ctypes.sizeof(information)):
                raise ctypes.WinError(ctypes.get_last_error())
            changed = information.changed
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, changed


@lru_cache(maxsize=65536)
def _cached_resource_hash(path: Path, stamp: tuple[int, int, int, int, int]) -> str:
    return content_hash(path)


def _resource_hash(path: Path) -> str:
    for _ in range(2):
        stamp = _resource_stamp(path)
        digest = _cached_resource_hash(path, stamp)
        if _resource_stamp(path) == stamp:
            return digest
    raise OSError("A render resource changed while it was being fingerprinted.")


def resource_hashes(paths: set[Path], *, watched: bool = False,
                    enumerated: frozenset[Path] = frozenset()) -> str:
    # A watched group validates its generation before and after the entire
    # capture. Reading each file once avoids redundant native handle queries.
    hash_file = content_hash if watched else _resource_hash

    def entry(path: Path) -> tuple[str, str | None]:
        return str(path), hash_file(path) if path in enumerated or path.is_file() else None

    ordered = sorted(paths)
    if watched and len(ordered) > 512:
        # Overlap file opens on large Windows installations. The directory
        # generation check still covers every file read by these workers.
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = dict(pool.map(entry, ordered))
    else:
        values = dict(map(entry, ordered))
    payload = json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _tree_files(root: Path, suffixes: frozenset[str] | None) -> set[Path]:
    if not root.is_dir():
        return set()
    if os.name == "nt" and (root.is_symlink() or root.is_junction()):
        raise OSError("Linked resource trees require a fresh native render.")
    found: set[Path] = set()
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                # On Windows DirEntry already has the link and junction flags
                # from directory enumeration. Avoid reopening every path.
                if os.name == "nt" and (entry.is_symlink() or entry.is_junction()):
                    raise OSError("Linked resource trees require a fresh native render.")
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                elif entry.is_file() and (suffixes is None or Path(entry.name).suffix.lower() in suffixes):
                    found.add(Path(entry.path))
    return found


class _DirectoryWatch:
    def __init__(self, path: Path, recursive: bool) -> None:
        import ctypes

        self.kernel, _ = _windows_api()
        # Include filename, directory, attributes, size, write, creation and
        # security changes. Access-time changes from reading are irrelevant.
        self.handle = self.kernel.FindFirstChangeNotificationW(str(path), recursive, 0x0000015F)
        if self.handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self.generation = 0

    def poll(self) -> int:
        import ctypes

        status = self.kernel.WaitForSingleObject(self.handle, 0)
        if status == 0:
            if not self.kernel.FindNextChangeNotification(self.handle):
                raise ctypes.WinError(ctypes.get_last_error())
            self.generation += 1
        elif status != 258:  # WAIT_TIMEOUT
            raise ctypes.WinError(ctypes.get_last_error())
        return self.generation

    def close(self) -> None:
        self.kernel.FindCloseChangeNotification(self.handle)


_lock = threading.RLock()
_watches: dict[tuple[Path, bool], tuple[tuple[int, int, int], _DirectoryWatch]] = {}
_groups: dict[tuple, tuple[tuple, str]] = {}


def _watch_generations(directories: tuple[Path, ...], files: tuple[Path, ...]) -> tuple:
    watched = set()
    for path in (*directories, *(file.parent for file in files)):
        current = path
        while not current.is_dir() and current != current.parent:
            current = current.parent
        watched.add((current, current == path and path in directories))
    generations = []
    for key in sorted(watched):
        stat = key[0].stat()
        identity = (stat.st_dev, stat.st_ino, stat.st_birthtime_ns)
        previous = _watches.get(key)
        if previous is None or previous[0] != identity:
            watch = _DirectoryWatch(*key)
            if previous is not None:
                previous[1].close()
            _watches[key] = (identity, watch)
        else:
            watch = previous[1]
        generations.append((key, identity, watch.poll()))
    return tuple(generations)


def resource_group(directories: tuple[Path, ...] = (), files: tuple[Path, ...] = (), *,
                   suffixes: frozenset[str] | None = None) -> str:
    """Cache a stable resource group while native directory watches stay quiet."""
    key = (directories, files, suffixes)
    with _lock:
        for _ in range(2):
            before = None
            if os.name == "nt" and not any(path.is_symlink() for path in files):
                try:
                    before = _watch_generations(directories, files)
                except OSError:
                    pass
            previous = _groups.get(key)
            if before is not None and previous and previous[0] == before:
                return previous[1]
            enumerated: set[Path] = set()
            for directory in directories:
                enumerated.update(_tree_files(directory, suffixes))
            digest = resource_hashes(set(files) | enumerated, watched=before is not None,
                                     enumerated=frozenset(enumerated) if before is not None else frozenset())
            if before is None:
                return digest
            after = _watch_generations(directories, files)
            if after == before:
                _groups[key] = (after, digest)
                return digest
    raise OSError("Renderer resources changed during dependency capture.")


@atexit.register
def _close_watches() -> None:
    for _, watch in _watches.values():
        watch.close()
