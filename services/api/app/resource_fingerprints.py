"""Content digests with native change detection for large renderer resources."""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import stat
import threading
from collections.abc import Callable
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


_FileStamp = tuple[int, int, int, int, int]
_PathState = tuple[int, _FileStamp] | None


class _ResourceChanged(OSError):
    pass


def _stamp(info: os.stat_result, fd: int | None = None) -> _FileStamp:
    changed = info.st_ctime_ns
    if os.name == "nt" and fd is not None:
        import ctypes
        import msvcrt

        kernel, information_type = _windows_api()
        information = information_type()
        if not kernel.GetFileInformationByHandleEx(msvcrt.get_osfhandle(fd), 0,
                                                   ctypes.byref(information), ctypes.sizeof(information)):
            raise ctypes.WinError(ctypes.get_last_error())
        changed = information.changed
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, changed


def _resource_stamp(path: Path) -> _FileStamp:
    if os.name == "nt":
        # st_ctime is not ChangeTime on Windows. Query the very handle used to identify the file.
        with path.open("rb") as stream:
            return _stamp(os.fstat(stream.fileno()), stream.fileno())
    return _stamp(path.stat())


@lru_cache(maxsize=65536)
def _cached_resource_hash(path: Path, stamp: _FileStamp) -> str:
    with path.open("rb") as stream:
        fd = stream.fileno()
        if _stamp(os.fstat(fd), fd) == stamp:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if _stamp(os.fstat(fd), fd) == stamp:
                return digest
    # Do not memoize a digest of a replacement (or partly written) file under an old stamp.
    raise _ResourceChanged("A render resource changed while it was being fingerprinted.")


def _resource_hash(path: Path) -> str:
    for _ in range(2):
        stamp = _resource_stamp(path)
        try:
            digest = _cached_resource_hash(path, stamp)
        except _ResourceChanged:
            continue
        if _resource_stamp(path) == stamp:
            return digest
    raise _ResourceChanged("A render resource changed while it was being fingerprinted.")


def _group_digest(values: dict[str, str | None]) -> str:
    payload = json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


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
    return _group_digest(values)


def _tree_files(root: Path, suffixes: frozenset[str] | None, *,
                observe: Callable[[Path], _PathState] | None = None) -> set[Path]:
    if observe is not None:
        observe(root)  # Also record currently missing roots.
    if not root.is_dir():
        return set()
    if os.name == "nt" and (root.is_symlink() or root.is_junction()):
        raise OSError("Linked resource trees require a fresh native render.")
    found: set[Path] = set()
    pending = [root]
    while pending:
        current = pending.pop()
        if observe is not None and current != root:
            observe(current)  # Before readdir; a concurrent rename/addition invalidates this capture.
        with os.scandir(current) as entries:
            for entry in entries:
                # On Windows DirEntry already has the link and junction flags
                # from directory enumeration. Avoid reopening every path.
                if os.name == "nt" and (entry.is_symlink() or entry.is_junction()):
                    raise OSError("Linked resource trees require a fresh native render.")
                if observe is not None and entry.is_symlink():
                    # A link target can appear/change outside this directory without changing its mtime.
                    observe(Path(entry.path))
                    if entry.is_dir():
                        raise OSError("Linked resource directories require a fresh native render.")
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


class _Inventory:
    """Portable snapshot: directory times guard membership, file change times guard content."""
    def __init__(self) -> None:
        self.states: dict[Path, _PathState] = {}

    @staticmethod
    def state(path: Path) -> _PathState:
        try:
            info = path.stat()
            return info.st_mode, _stamp(info)
        except (FileNotFoundError, NotADirectoryError):
            return None

    def observe(self, path: Path) -> _PathState:
        value = self.state(path)
        if path in self.states and self.states[path] != value:
            raise _ResourceChanged("Resource inventory changed while being scanned.")
        self.states[path] = value
        return value

    def unchanged(self) -> bool:
        return all(self.state(path) == value for path, value in self.states.items())


_groups: dict[tuple, tuple[tuple | _Inventory, str]] = {}


def _remember_group(key: tuple, state: tuple | _Inventory, digest: str) -> None:
    # Bound retained POSIX manifests (and Windows group summaries) when resource selections vary.
    if key not in _groups and len(_groups) >= 32:
        del _groups[next(iter(_groups))]
    _groups[key] = state, digest


def _portable_group(key: tuple, directories: tuple[Path, ...], files: tuple[Path, ...],
                    suffixes: frozenset[str] | None) -> str:
    previous = _groups.get(key)
    if previous and isinstance(previous[0], _Inventory) and previous[0].unchanged():
        return previous[1]
    for _ in range(2):
        snapshot = _Inventory()
        selected = set(files)
        try:
            for directory in directories:
                selected.update(_tree_files(directory, suffixes, observe=snapshot.observe))
            values: dict[str, str | None] = {}
            for path in selected:
                entry = snapshot.observe(path)
                values[str(path)] = _cached_resource_hash(path, entry[1]) if entry and stat.S_ISREG(entry[0]) else None
            if snapshot.unchanged():
                digest = _group_digest(values)
                _remember_group(key, snapshot, digest)
                return digest
        except (FileNotFoundError, NotADirectoryError, _ResourceChanged):
            # The tree changed between stat/open/readdir. Never publish a partial inventory.
            continue
    raise OSError("Renderer resources changed during dependency capture.")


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
    """Return the same content-derived digest after revalidating its entire dependency set."""
    key = (directories, files, suffixes)
    with _lock:
        if os.name != "nt":
            return _portable_group(key, directories, files, suffixes)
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
                _remember_group(key, after, digest)
                return digest
    raise OSError("Renderer resources changed during dependency capture.")


@atexit.register
def _close_watches() -> None:
    for _, watch in _watches.values():
        watch.close()
