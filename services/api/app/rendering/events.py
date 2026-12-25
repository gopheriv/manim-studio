"""Owner-scoped render SSE. The database is authoritative; notifications carry no job data."""
from __future__ import annotations

import asyncio
import codecs
import json
import os
import stat
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from ..account_context import account_id, hosted_mode
from ..browser_sessions import COOKIE, session_account
from ..db import session_scope
from ..models import RenderJobRecord
from ..schemas import RenderJobResponse
from ..storage import data_root
from .models import RenderJob, job_response
from .repository import RenderRepository

if TYPE_CHECKING:
    from ..artifact_storage import ArtifactStore
    from .manager import RenderManager

# Other API/Celery processes do not share the in-process wakeup. A scoped, short-lived
# DB read reconciles those writes, queue position and log-only appends even with no hint.
RECONCILE_SECONDS = 2.5
SHARED_CHECK_SECONDS = .2
HEARTBEAT_SECONDS = 12.0
TAIL_BYTES = 8192
_MAX_STREAMS = 64
_MAX_STREAMS_PER_OWNER = 12


_MAGIC = b"ManimStudioRenderWake/v1\0"
_SLOT_SIZE = 16
_SLOTS = 256


def _pulse(job_id: str, *, publish: bool = False) -> bytes | None:
    """One bounded shared-volume table, never an artifact or a cache. The path is entirely server-owned.

    Each slot is an opaque random generation. Collisions/torn reads only spur extra scoped reads, not
    false status/log events. Read bytes, not mtimes: replacement, clock resolution and restored mtimes
    cannot conceal a new token. Missing/unreadable hints always fall back to the database.
    """
    try:
        offset = len(_MAGIC) + UUID(job_id).bytes[-1] * _SLOT_SIZE
        path = data_root().resolve() / ".render-status-wakes-v1"
        flags = (os.O_RDWR if publish else os.O_RDONLY) | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        created = False
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            if not publish:
                return None
            try:
                fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
                created = True
            except FileExistsError:
                fd = os.open(path, flags)
        with os.fdopen(fd, "r+b" if publish else "rb", buffering=0) as f:
            actual, listed = os.fstat(f.fileno()), path.lstat()
            if (not stat.S_ISREG(listed.st_mode) or not os.path.samestat(actual, listed)
                    or actual.st_nlink != 1 or actual.st_size > len(_MAGIC) + _SLOTS * _SLOT_SIZE):
                return None
            if created:
                f.write(_MAGIC)
            elif f.read(len(_MAGIC)) != _MAGIC:
                return None  # Never overwrite unrelated data, even at this reserved name.
            f.seek(offset)
            if publish:
                f.write(os.urandom(_SLOT_SIZE))
            else:
                return f.read(_SLOT_SIZE)
    except (OSError, ValueError):
        pass  # A hint is optional, never a condition for committing or reading render state.
    return None


class Subscription:
    def __init__(self, owner: str | None) -> None:
        self.owner = owner
        self.loop = asyncio.get_running_loop()
        self.changed = asyncio.Event()


_lock = threading.Lock()
_watchers: dict[str, set[Subscription]] = {}


def _subscribe(job_id: str, owner: str | None) -> Subscription:
    sub = Subscription(owner)
    with _lock:
        total = sum(len(group) for group in _watchers.values())
        own = sum(s.owner == owner for group in _watchers.values() for s in group)
        if total >= _MAX_STREAMS or own >= _MAX_STREAMS_PER_OWNER:
            raise HTTPException(429, "Too many active render streams. Use the status endpoint.", headers={"Retry-After": "3"})
        _watchers.setdefault(job_id, set()).add(sub)
    return sub


def _unsubscribe(job_id: str, sub: Subscription) -> None:
    with _lock:
        group = _watchers.get(job_id)
        if group is not None:
            group.discard(sub)
            if not group:
                del _watchers[job_id]


def notify_render_changed(job_id: str) -> None:
    """Call after a local transaction commits. Coalesce wakes; never queue snapshots or raw logs."""
    _pulse(job_id, publish=True)
    with _lock:
        watchers = tuple(_watchers.get(job_id, ()))
    for sub in watchers:
        try:
            sub.loop.call_soon_threadsafe(sub.changed.set)
        except RuntimeError:  # A disconnected client closed its loop while the transaction finished.
            _unsubscribe(job_id, sub)


async def _wait(sub: Subscription, job_id: str, generation: bytes | None, worker_mode: bool) -> bytes | None:
    # Production API and Celery workers share studio-data (not their Python heap). Read only a tiny
    # slot at the hot cadence, not a database row/session per tick. Without a working pulse table
    # on a worker deployment, reconcile at least as often as the old browser polling cadence.
    interval = min(RECONCILE_SECONDS, .75) if worker_mode and generation is None else RECONCILE_SECONDS
    deadline = monotonic() + interval
    while True:
        try:
            await asyncio.wait_for(sub.changed.wait(), min(SHARED_CHECK_SECONDS, max(0, deadline - monotonic())))
        except TimeoutError:
            pass
        local = sub.changed.is_set()
        sub.changed.clear()
        current = await run_in_threadpool(_pulse, job_id)
        if local or current != generation or monotonic() >= deadline:
            return current


def status_response(manager: RenderManager, job: RenderJob) -> RenderJobResponse:
    response = job_response(job)
    if job.status == "queued" and not job.message:
        ahead = manager.queued_ahead(job.id)
        if ahead is not None:
            label = "Next in line for the render worker." if ahead == 0 else (
                f"Waiting for the render worker: {ahead} render{'s' if ahead != 1 else ''} ahead of yours."
            )
            response = response.model_copy(update={"message": label})
    return response


@dataclass(frozen=True)
class LogTail:
    start: int
    data: bytes


def _tail(store: ArtifactStore, location: str, *, final: bool) -> LogTail | None:
    """Read at most one window, including for object storage. Never call unbounded read_text."""
    try:
        tail = store.read_tail(location, TAIL_BYTES)
        if tail is None:
            return None
        start, data = tail
    except (OSError, ValueError):
        return None
    # Do not split a UTF-8 code point at either edge of the rolling window.
    if start:
        skipped = 0
        while skipped < len(data) and data[skipped] & 0xC0 == 0x80:
            skipped += 1
        start += skipped
        data = data[skipped:]
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    decoder.decode(data, final=final)
    pending, _ = decoder.getstate()
    return LogTail(start, data[:-len(pending)] if pending else data)


def _delta(previous: LogTail | None, current: LogTail | None) -> dict | None:
    if current == previous:
        return None
    if current is None:
        return {"reset": True, "text": ""}
    if previous is not None:
        shared = previous.start + len(previous.data) - current.start
        if (0 < shared <= len(current.data) and current.start >= previous.start
                and current.data[:shared] == previous.data[-shared:]):
            added = current.data[shared:]
            return {"reset": False, "text": added.decode("utf-8", errors="replace")} if added else None
    return {"reset": True, "text": current.data.decode("utf-8", errors="replace")}


@dataclass
class Snapshot:
    status: RenderJobResponse
    tail: LogTail | None


def _snapshot(manager: RenderManager, job_id: str, scoped: bool, owner: str | None, token: str | None) -> Snapshot | None:
    if scoped:  # A signed-out/expired/disabled account must not retain a long-lived feed.
        account = session_account(token)
        if owner is None or account is None or account.id != owner or account_id.get() != owner:
            return None
    with session_scope() as session:
        record = session.get(RenderJobRecord, job_id)  # StudioSession applies the same owner filter as ordinary GET.
        if record is None:
            return None
        job = RenderRepository.job_from_record(record)
        location = record.logs_path
    status = status_response(manager, job)
    return Snapshot(status, _tail(manager.artifact_store, location, final=job.status not in {"queued", "running"}))


def _event(name: str, data: str) -> str:
    return f"event: {name}\ndata: {data}\n\n"


class _SubscribedResponse(StreamingResponse):
    """Release a slot even if the client leaves before the body iterator starts."""
    def __init__(self, content: AsyncIterator[str], job_id: str, sub: Subscription) -> None:
        super().__init__(content, media_type="text/event-stream", headers={
            "Cache-Control": "private, no-store", "X-Accel-Buffering": "no",
        })
        self.job_id, self.subscription = job_id, sub

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            _unsubscribe(self.job_id, self.subscription)


async def render_event_stream(manager: RenderManager, job_id: str, request: Request) -> StreamingResponse:
    scoped, owner = hosted_mode(), account_id.get()
    token = request.cookies.get(COOKIE) if scoped else None
    sub = _subscribe(job_id, owner)  # Subscribe before the first read so a concurrent committed transition isn't missed.
    try:
        generation = await run_in_threadpool(_pulse, job_id)
        initial = await run_in_threadpool(_snapshot, manager, job_id, scoped, owner, token)
        if initial is None:
            raise HTTPException(404, "Render job not found")
    except BaseException:
        _unsubscribe(job_id, sub)
        raise

    async def body() -> AsyncIterator[str]:
        previous: Snapshot | None = None
        current: Snapshot | None = initial
        last_write = monotonic()
        previous_generation = generation
        while current is not None and not await request.is_disconnected():
            delta = _delta(previous.tail if previous else None, current.tail)
            if delta is not None:  # Emit the final log chunk before status; browsers close on a terminal status.
                yield _event("logs", json.dumps(delta, separators=(",", ":")))
                last_write = monotonic()
            if previous is None or current.status != previous.status:
                yield _event("status", current.status.model_dump_json(by_alias=True))
                last_write = monotonic()
            if current.status.status not in {"queued", "running"}:
                return
            if monotonic() - last_write >= HEARTBEAT_SECONDS:
                yield ": heartbeat\n\n"
                last_write = monotonic()
            previous = current
            previous_generation = await _wait(sub, job_id, previous_generation, manager.queue_mode in {"celery", "worker"})
            current = await run_in_threadpool(_snapshot, manager, job_id, scoped, owner, token)

    return _SubscribedResponse(body(), job_id, sub)
