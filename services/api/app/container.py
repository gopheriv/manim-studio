"""Lazy service primitives and graceful application shutdown."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

logger = logging.getLogger(__name__)


class LazyThreadPoolExecutor:
    """ThreadPoolExecutor created on first submission so importing the app never parses env or spawns threads."""

    def __init__(self, max_workers_factory: Callable[[], int], *, thread_name_prefix: str) -> None:
        self._max_workers_factory = max_workers_factory
        self._thread_name_prefix = thread_name_prefix
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False

    def _ensure(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._closed:
                raise RuntimeError("Cannot schedule new futures after shutdown")
            if self._executor is None:
                workers = max(1, self._max_workers_factory())
                self._executor = ThreadPoolExecutor(
                    max_workers=workers,
                    thread_name_prefix=self._thread_name_prefix,
                )
            return self._executor

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        return self._ensure().submit(fn, *args, **kwargs)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._lock:
            executor = self._executor
            self._executor = None
            self._closed = True
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=cancel_futures)

    def reopen(self) -> None:
        """Allow subsequent TestClient lifespans in the same process to schedule work again."""
        with self._lock:
            self._closed = False


def shutdown_services() -> None:
    """Drain background executors, stop supervised renders, close HTTP pools, and dispose DB engines."""
    from . import api_support, db, http_client

    try:
        api_support.pipeline_executor.shutdown(wait=False, cancel_futures=True)
    except Exception:
        logger.exception("Error shutting down pipeline executor")

    shutdown_rm = getattr(api_support.render_manager, "shutdown", None)
    if callable(shutdown_rm):
        try:
            shutdown_rm(wait=False)
        except Exception:
            logger.exception("Error shutting down render manager")

    try:
        http_client.close_pools()
    except Exception:
        logger.exception("Error closing HTTP connection pools")

    dispose = getattr(db, "dispose_engines", None)
    if callable(dispose):
        try:
            dispose()
        except Exception:
            logger.exception("Error disposing SQLAlchemy engines")


def startup_services() -> None:
    """Re-open lazy executors on lifespan entry (supporting multiple TestClient cycles per process)."""
    from . import api_support

    reopen_pipeline = getattr(api_support.pipeline_executor, "reopen", None)
    if callable(reopen_pipeline):
        reopen_pipeline()
    reopen_rm = getattr(api_support.render_manager, "reopen", None)
    if callable(reopen_rm):
        reopen_rm()
