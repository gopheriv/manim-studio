"""Process-local scheduling hints. Only a durable queue scan decides which jobs may run."""
from __future__ import annotations

import threading
from time import monotonic

FALLBACK_SECONDS = 15.0


class _RecoveryStop(threading.Event):
    def __init__(self, wakeup: RecoveryWakeup) -> None:
        super().__init__()
        self.wakeup = wakeup

    def set(self) -> None:
        super().set()
        self.wakeup.notify()


class RecoveryWakeup:
    """Coalesce bursts without losing a commit between a scan and the ensuing wait."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pulse = threading.Event()
        self._generation = 0
        self._due: float | None = None
        self._deferred: dict[str, float] = {}

    def stop_token(self) -> threading.Event:
        return _RecoveryStop(self)

    def _signal(self) -> None:
        # Each waiter retains the event it observed, so one waiter cannot clear another's notification.
        self._pulse.set()
        self._pulse = threading.Event()

    def notify(self) -> None:
        with self._lock:
            self._generation += 1
            self._signal()

    def retry_after(self, seconds: float) -> None:
        due = monotonic() + max(0, seconds)
        with self._lock:
            if self._due is None or due < self._due:
                self._due = due
                self._signal()  # Recompute the wait; this is not a request to scan before the retry is due.

    def defer_job(self, job_id: str, seconds: float) -> None:
        # A held account slot or a transient setup failure must not make the oldest local job spin.
        with self._lock:
            self._deferred[job_id] = monotonic() + seconds
        self.retry_after(seconds)

    def deferred(self, job_id: str) -> bool:
        with self._lock:
            return self._deferred.get(job_id, 0) > monotonic()

    def checkpoint(self) -> int:
        with self._lock:
            now = monotonic()
            if self._due is not None and self._due <= now:
                self._deferred = {key: due for key, due in self._deferred.items() if due > now}
                self._due = min(self._deferred.values(), default=None)
            return self._generation

    def wait(self, observed: int, stop: threading.Event) -> None:
        deadline = monotonic() + FALLBACK_SECONDS
        own_stop = isinstance(stop, _RecoveryStop) and stop.wakeup is self
        while not stop.is_set():
            with self._lock:
                delay = (deadline if self._due is None else min(self._due, deadline)) - monotonic()
                if self._generation != observed or delay <= 0:
                    return
                pulse = self._pulse
            # Lifespan stops wake this event directly. Legacy callers passing a plain Event still
            # stop promptly; their cheap cancellation check does not run a database sweep.
            pulse.wait(delay if own_stop else min(delay, 1.0))
