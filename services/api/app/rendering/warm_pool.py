"""A single bounded, single-use standby for opt-in private Cairo execution.

Preloading moves import work into idle time; it does not remove the CPU/memory cost of an
interpreter. No caller waits for preloading and no dispatched job is retried on another path.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..account_context import account_id
from ..config import get_settings
from ..render_identity import RenderEnvironment, RenderIdentity, canonical_hash, capture_environment
from ..telemetry import record
from ..warm_native import ADMIT, APP, READY, WarmJob, config_override
from .diagnostics import sandbox_required
from .models import _NATIVE_LOCK

IDLE_GRACE_SECONDS = 1.5
IDLE_SECONDS = 60
STARTUP_SECONDS = 30


def warm_enabled(queue_mode: str) -> bool:
    return (os.environ.get("MANIM_STUDIO_WARM_RENDERER") == "1" and queue_mode == "local"
            and not sandbox_required() and get_settings().hosted.role == "studio" and account_id.get() is None
            and "--reload" not in sys.argv and not any(
                os.environ.get(key, "").lower() in {"1", "true", "yes", "on"}
                for key in ("MANIM_STUDIO_DEV_RELOAD", "UVICORN_RELOAD")))


def _import_key(environment: RenderEnvironment) -> str | None:
    # These are the resources consumed by the preimport, not the edited graph or selected frames.
    required = {"manim", "userConfig", "backend", "environment"}
    if not required.issubset(environment.resources) or environment.engine_version != "0.21.0":
        return None
    return canonical_hash({"resources": {k: environment.resources[k] for k in sorted(required)},
                           "runtime": {k: environment.dependencies.get(k) for k in
                                       ("python", "platform", "manim", "numpy", "scipy", "Pillow", "pycairo", "manimpango", "av", "sympy")}})


def warm_job_key(queue_mode: str, identity: RenderIdentity, compiled_source_hash: str | None, directory: Path,
                 *, owned: bool = False) -> str | None:
    if (owned or compiled_source_hash is None or not identity.ir_digest or not warm_enabled(queue_mode)
            or not identity.environment.cacheable or identity.source_hash != compiled_source_hash
            or identity.environment.dependencies.get("renderer") != "cairo"):
        return None
    # The pinned Manim loads these configs during import. Do not activate user plugins or miss a job-local config.
    if config_override(directory):
        return None
    return _import_key(identity.environment)


@dataclass
class _Seat:
    key: str
    process: subprocess.Popen[str]
    born: float = field(default_factory=time.monotonic)
    ready: bool = False
    retiring: bool = False


def _disconnect(process: subprocess.Popen[str]) -> None:
    # A closed pipe is also how a dead API process or interrupted native job is reaped by the supervisor.
    if process.stdin:
        try:
            process.stdin.close()
        except OSError:
            pass

class WarmPool:
    def __init__(self, queue_mode: Callable[[], str] | None = None) -> None:
        self._lock = threading.Lock()
        self._queue_mode = queue_mode or (lambda: "local")
        self._seat: _Seat | None = None
        self._closed = False
        self._running: weakref.WeakSet[subprocess.Popen[str]] = weakref.WeakSet()
        self._active = 0
        self._generation = 0
        self._starting = False
        self._timer: threading.Timer | None = None
        self._nomination: tuple[str, dict[str, str]] | None = None

    @staticmethod
    def _live(seat: _Seat | None) -> bool:
        return bool(seat and not seat.retiring and seat.process.poll() is None and time.monotonic() - seat.born < IDLE_SECONDS - 2)

    @property
    def ready(self) -> bool:
        with self._lock:
            return bool(self._seat and self._seat.ready and self._live(self._seat) and warm_enabled(self._queue_mode()))

    @property
    def standby_pid(self) -> int | None:
        """Supervisor PID for local diagnostics, never serialized into public job responses."""
        with self._lock:
            return self._seat.process.pid if self._seat and self._live(self._seat) else None

    def _invalidate_timer(self) -> None:
        self._generation += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _retire_unready(self) -> None:
        seat = self._seat
        if seat and not seat.ready and not seat.retiring and seat.process.poll() is None:
            seat.retiring = True
            _disconnect(seat.process)
            record("native_worker_retired", reason="foreground_work")

    @contextmanager
    def foreground(self) -> Iterator[None]:
        """Keep imports off the critical path of overlapping preview and export operations."""
        with self._lock:
            self._active += 1
            self._invalidate_timer()
            self._retire_unready()
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1
                self._arm()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._invalidate_timer()
            self._nomination = None
            seat = self._seat
            if seat:
                seat.retiring = True
            running = list(self._running)
        for process in running:
            _disconnect(process)
        if seat:
            _disconnect(seat.process)
            try:
                seat.process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                record("native_worker_retired", reason="shutdown_pending")

    def reopen(self) -> None:
        with self._lock:
            self._closed = False

    def prime(self, key: str | None, env: dict[str, str]) -> None:
        """Nominate a standby after a successful render; require a quiet grace period before starting it."""
        if key is None:
            return
        with self._lock:
            if self._closed or not warm_enabled(self._queue_mode()):
                return
            if self._seat and self._seat.key == key and self._live(self._seat):
                return
            self._nomination = (key, dict(env))
            self._arm()

    def _arm(self) -> None:
        if self._closed or self._active or self._starting or self._timer is not None or self._nomination is None:
            return
        self._generation += 1
        timer = self._timer = threading.Timer(IDLE_GRACE_SECONDS, self._after_grace, (self._generation,))
        timer.daemon = True
        timer.start()

    def _after_grace(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation or self._closed or self._active:
                return
            self._timer = None
            nomination, self._nomination = self._nomination, None
            if nomination is None or not warm_enabled(self._queue_mode()):
                return
            key, env = nomination
            seat = self._seat
            if seat and seat.process.poll() is None:
                if seat.key != key or not self._live(seat):
                    seat.retiring = True
                    _disconnect(seat.process)
                return  # do not overlap standbys, even while a retiring one exits
            self._starting = True
        try:
            # Never hold the pool lock while starting Python. A foreground request can invalidate
            # the reservation even if the OS is slow to create the process.
            process = subprocess.Popen(
                [sys.executable, str(APP / "render_supervisor.py"), "--standby", _NATIVE_LOCK,
                 str(STARTUP_SECONDS), str(IDLE_SECONDS)],
                cwd=APP, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="ascii", start_new_session=os.name != "nt",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError:
            with self._lock:
                self._starting = False
                self._arm()
            return
        with self._lock:
            self._starting = False
            seat = self._seat = _Seat(key, process)
            if generation != self._generation or self._closed or self._active or not warm_enabled(self._queue_mode()):
                seat.retiring = True
                _disconnect(process)
                if process.stdout is not None:
                    process.stdout.close()
                record("native_worker_retired", reason="foreground_work")
                self._arm()
                return
            # The supervisor cannot start Manim until it sees this token. The write is one
            # byte to an empty pipe, while the generation is still protected by the lock.
            try:
                if process.stdin is None:
                    raise OSError("No native standby admission pipe.")
                process.stdin.write(ADMIT)
                process.stdin.flush()
            except OSError:
                seat.retiring = True
                _disconnect(process)
                if process.stdout is not None:
                    process.stdout.close()
                return
            threading.Thread(target=self._notice_ready, args=(seat,), name="manim-standby", daemon=True).start()

    def _notice_ready(self, seat: _Seat) -> None:
        try:
            if seat.process.stdout is None:
                raise OSError("No native standby control pipe.")
            with seat.process.stdout as control:
                ack = control.readline(128)
            with self._lock:
                current = self._seat is seat and not self._closed and not self._active and not seat.retiring
            good = current and ack.strip() == READY and _import_key(capture_environment("")) == seat.key
        except (OSError, ValueError, subprocess.SubprocessError):
            good = False
        with self._lock:
            if (good and self._seat is seat and not self._closed and not self._active
                    and self._live(seat) and warm_enabled(self._queue_mode())):
                seat.ready = True
                record("native_worker_ready", idle_grace_ms=round(IDLE_GRACE_SECONDS * 1000),
                       preload_ms=round((time.monotonic() - seat.born) * 1000))
                return
            seat.retiring = True
        _disconnect(seat.process)

    def take(self, key: str | None, job: WarmJob | None, *, kind: str) -> subprocess.Popen[str] | None:
        reason = "ineligible"
        with self._lock:
            pending = self._timer is not None
            self._invalidate_timer()
            seat = self._seat
            self._retire_unready()
            if key is not None and job is not None and not self._closed and warm_enabled(self._queue_mode()):
                reason = "cold_start"
                if seat and seat.retiring:
                    reason = "preload_interrupted"
                elif pending or self._nomination is not None:
                    reason = "idle_grace"
                elif self._starting:
                    reason = "preload_interrupted"
                if seat and seat.key == key and seat.ready and self._live(seat):
                    self._seat = None
                    try:
                        if seat.process.stdin is None:
                            raise OSError("No native standby dispatch pipe.")
                        seat.process.stdin.write(job.wire().decode("ascii"))
                        seat.process.stdin.flush()
                    except OSError:
                        _disconnect(seat.process)
                        raise  # The task may have been accepted. Never silently render it twice.
                    self._running.add(seat.process)
                    record("native_worker", kind=kind, mode="warm", reason="preloaded")
                    return seat.process
                if seat and seat.ready:
                    reason = "environment_changed" if seat.key != key else "expired"
        record("native_worker", kind=kind, mode="cold", reason=reason)
        return None
