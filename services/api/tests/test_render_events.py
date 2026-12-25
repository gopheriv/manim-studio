"""Render progress through the real ASGI stack: isolation, live transitions, reconciliation and bounded tails."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app import api_support
from app.artifact_storage import LocalArtifactStore, S3ArtifactStore
from app.browser_sessions import COOKIE, sign_in, sign_out
from app.db import session_scope
from app.main import app
from app.manage_accounts import create_account
from app.models import RenderJobRecord
from app.rendering import events
from app.rendering.events import TAIL_BYTES, _delta, _tail


class Feed:
    """Drive a real request without HTTPX's ASGI transport buffering the entire event stream."""
    def __init__(self, path, cookie=None):
        self.path = path
        self.headers = [(b"cookie", f"{COOKIE}={cookie}".encode())] if cookie else []

    async def __aenter__(self):
        self.disconnected = asyncio.Event()
        self.messages = asyncio.Queue()
        sent_request = False

        async def receive():
            nonlocal sent_request
            if not sent_request:
                sent_request = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await self.disconnected.wait()
            return {"type": "http.disconnect"}

        scope = {"type": "http", "method": "GET", "path": self.path, "raw_path": self.path.encode(),
                 "root_path": "", "query_string": b"", "scheme": "https", "http_version": "1.1",
                 "asgi": {"version": "3.0", "spec_version": "2.3"}, "headers": self.headers,
                 "server": ("studio.test", 443), "client": ("127.0.0.1", 1234)}
        self.task = asyncio.create_task(app(scope, receive, self.messages.put))
        response = await self.next_message()
        assert response["type"] == "http.response.start" and response["status"] == 200, response
        headers = dict(response["headers"])
        assert headers[b"content-type"].startswith(b"text/event-stream")
        assert headers[b"x-accel-buffering"] == b"no"
        assert b"no-store" in headers[b"cache-control"]
        return self

    async def next_message(self):
        return await asyncio.wait_for(self.messages.get(), 5)

    async def event(self):
        while True:
            msg = await self.next_message()
            assert msg["type"] == "http.response.body"
            if not msg.get("body"):
                return None
            lines = msg["body"].decode().rstrip("\n").split("\n")
            if lines[0].startswith(":"):
                continue
            return lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: "))

    async def __aexit__(self, *_exc):
        self.disconnected.set()
        await asyncio.wait_for(self.task, 5)


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return tmp_path


def _job(path, status="running", owner=None):
    job_id, now = str(uuid4()), datetime.now(UTC)
    with session_scope() as session:
        session.add(RenderJobRecord(id=job_id, owner_id=owner, status=status, quality="low", created_at=now, updated_at=now,
                                    logs_path=str(path), request_data={"renderStage": "running"}))
    return job_id


def test_post_commit_stage_push_final_tail_and_cleanup(isolated, monkeypatch):
    # Wakes must deliver without waiting for the durable reconciliation timer.
    monkeypatch.setattr(events, "RECONCILE_SECONDS", 25)
    path = isolated / "progress.log"
    path.write_text("first\n", encoding="utf-8", newline="\n")
    jid = _job(path)
    url = f"/api/renders/{jid}"
    initial = TestClient(app).get(url).json()

    async def run():
        async with Feed(url + "/events") as feed:
            assert await feed.event() == ("logs", {"text": "first\n", "reset": True})
            assert await feed.event() == ("status", initial)
            path.write_text("first\nsecond\n", encoding="utf-8", newline="\n")
            await asyncio.to_thread(api_support.render_manager._set_status, jid, "running", "Encoding.", stage="encoding")
            assert await feed.event() == ("logs", {"text": "second\n", "reset": False})
            label, progress = await feed.event()
            assert (label, progress["stage"], progress["message"]) == ("status", "encoding", "Encoding.")
            with path.open("a", encoding="utf-8", newline="\n") as log:
                log.write("last\n")
            await asyncio.to_thread(api_support.render_manager.cancel, jid)
            assert await feed.event() == ("logs", {"text": "last\n", "reset": False})
            label, progress = await feed.event()
            assert label == "status" and progress["status"] == "cancelled" and progress["artifactUrl"] is None
            assert await feed.event() is None

    asyncio.run(run())
    assert jid not in events._watchers


def test_external_commit_log_only_reconnect_capacity_and_disconnect(isolated, monkeypatch):
    monkeypatch.setattr(events, "RECONCILE_SECONDS", .05)
    monkeypatch.setattr(events, "_MAX_STREAMS_PER_OWNER", 1)
    path = isolated / "render.log"
    jid = _job(path, "queued")
    url = f"/api/renders/{jid}/events"

    async def run():
        async with Feed(url) as feed:
            label, state = await feed.event()
            assert label == "status" and state["message"] == "Next in line for the render worker."
            assert (await asyncio.to_thread(TestClient(app).get, url)).status_code == 429
            path.write_text("worker log\n", encoding="utf-8", newline="\n")
            assert await feed.event() == ("logs", {"reset": True, "text": "worker log\n"})
            # External service/worker wrote the DB independently, with no in-process wake and even an unchanged timestamp.
            with session_scope() as session:
                session.execute(update(RenderJobRecord).where(RenderJobRecord.id == jid)
                                .values(status="running", request_data={"renderStage": "verifying"}))
            label, state = await feed.event()
            assert label == "status" and state["stage"] == "verifying"
        assert jid not in events._watchers
        async with Feed(url) as feed:
            assert await feed.event() == ("logs", {"reset": True, "text": "worker log\n"})
            assert (await feed.event())[1]["stage"] == "verifying"

    asyncio.run(run())
    assert jid not in events._watchers
    assert TestClient(app).get(f"/api/renders/{uuid4()}/events").status_code == 404


def test_hosted_open_and_revoked_session(isolated, monkeypatch):
    origin = "https://studio.test"
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", origin)
    a = create_account("sse-owner", "test render password")
    create_account("sse-other", "test render password")
    _, alice = sign_in("sse-owner", "test render password")
    _, bob = sign_in("sse-other", "test render password")
    path = isolated / "own.log"
    jid = _job(path, owner=a)
    url = f"/api/renders/{jid}/events"
    client = TestClient(app, base_url=origin)
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"cookie": f"{COOKIE}={bob}"}).status_code == 404

    async def run():
        async with Feed(url, alice) as feed:
            assert (await feed.event())[1]["id"] == jid
            sign_out(alice)
            path.write_text("must not arrive", encoding="utf-8")
            events.notify_render_changed(jid)
            assert await feed.event() is None

    asyncio.run(run())
    assert jid not in events._watchers


def test_log_tail_rotation_utf8_and_object_range(isolated):
    path = isolated / "session.log"
    store = LocalArtifactStore()
    head = b"z" * (TAIL_BYTES + 9)
    path.write_bytes(head + b"\xf0\x9f")
    first = _tail(store, str(path), final=False)
    assert first and len(first.data) <= TAIL_BYTES and first.data.endswith(b"z")
    path.write_bytes(head + "🚀".encode())
    second = _tail(store, str(path), final=False)
    assert _delta(first, second) == {"reset": False, "text": "🚀"}
    path.write_bytes(b"new")
    assert _delta(second, _tail(store, str(path), final=False)) == {"reset": True, "text": "new"}
    path.write_bytes(b"NEW")  # A same-length rewrite, not an append.
    assert _tail(store, str(path), final=False).data == b"NEW"

    client = Mock()
    body = BytesIO(b"abcdef")
    client.get_object.return_value = {"Body": body, "ContentRange": "bytes 100-105/106"}
    remote = S3ArtifactStore("private", client, "studio")
    assert remote.read_tail("s3://private/studio/jobs/log", 6) == (100, b"abcdef")
    client.get_object.assert_called_once_with(Bucket="private", Key="studio/jobs/log", Range="bytes=-6")
    assert body.closed


def test_shared_wakes_bounded_collisions_restored_stamp_and_readonly(isolated, monkeypatch):
    import os
    from uuid import UUID

    observed = str(UUID(int=17))
    events._pulse(observed, publish=True)
    path = isolated / ".render-status-wakes-v1"
    stamp = path.stat()
    was = events._pulse(observed)
    assert was and len(was) == 16
    collisions = 0
    for n in range(256):
        # Different jobs, one in each shard. Exactly the one sharing the slot causes an extra read.
        events._pulse(str(UUID(int=256 + n)), publish=True)
        current = events._pulse(observed)
        collisions += current != was
        was = current
    assert collisions == 1
    assert len(list(isolated.glob(".render-status-wakes*"))) == 1
    assert path.stat().st_size == len(events._MAGIC) + 4096
    events._pulse(observed, publish=True)
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert events._pulse(observed) != was  # Contents, not mtime, signal a committed transition.
    path.write_bytes(b"unrelated content")
    events._pulse(observed, publish=True)
    assert path.read_bytes() == b"unrelated content" and events._pulse(observed) is None

    # An API on a read-only/different volume can always get authoritative state without the table.
    def readonly(*_args, **_kwargs):
        raise PermissionError("read only")
    monkeypatch.setattr(events.os, "open", readonly)
    assert events._pulse(observed, publish=True) is None
    assert events._pulse(observed) is None
