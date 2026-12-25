"""Find programs and package versions without walking PATH and every package for each request."""
from __future__ import annotations

import importlib.metadata
import os
import shutil
import sysconfig
import time
from collections.abc import Callable
from functools import lru_cache

_SECONDS = 5  # A program that was just installed is found after this time.


@lru_cache(maxsize=256)
def _found(which: Callable[..., str | None], name: str, path: str | None, period: int) -> str | None:
    return which(name, path=path)


def find_tool(name: str, path: str | None) -> str | None:
    """The program's path. Callers that depend on its contents still check the file itself."""
    return _found(shutil.which, name, path, int(time.monotonic() // _SECONDS))


@lru_cache(maxsize=64)
def _version(name: str, packages_changed: int) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unavailable"


def package_version(name: str) -> str:
    """The installed version; installing, upgrading or removing a package changes its folder's time."""
    try:
        changed = os.stat(sysconfig.get_path("purelib")).st_mtime_ns
    except OSError:
        changed = time.monotonic_ns()
    return _version(name, changed)
