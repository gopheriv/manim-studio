"""One busy account cannot keep the render worker to itself: accounts take turns."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.account_context import account_id
from app.account_quotas import RenderAccountBusy
from app.db import session_scope
from app.manage_accounts import create_account
from app.models import RenderJobRecord
from app.rendering import RenderManager


@pytest.fixture
def accounts(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return create_account("alice", "alice password 123"), create_account("bob", "bob password 1234")


def job(owner: str, status: str, created: datetime, updated: datetime | None = None) -> str:
    job_id = str(uuid4())
    token = account_id.set(owner)
    try:
        with session_scope() as session:
            session.add(RenderJobRecord(id=job_id, project_id=None, status=status, quality="preview", created_at=created,
                                        updated_at=updated or created, request_data={}, cancel_requested=False,
                                        logs_path="unused"))
    finally:
        account_id.reset(token)
    return job_id


def status(job_id: str) -> str:
    with session_scope() as session:
        return session.get(RenderJobRecord, job_id).status


def test_an_account_already_served_steps_back_for_one_that_is_waiting(accounts):
    alice, bob = accounts
    worker = RenderManager(queue_mode="worker")
    start = datetime.now(UTC) - timedelta(minutes=10)
    job(alice, "succeeded", start, start + timedelta(minutes=4))  # Alice's first render ran while Bob waited.
    alice_second = job(alice, "queued", start + timedelta(seconds=1))
    bob_first = job(bob, "queued", start + timedelta(minutes=1))

    with pytest.raises(RenderAccountBusy):
        worker._begin_attempt(alice_second)
    assert status(alice_second) == "queued"  # Untouched; the task retries it shortly.

    assert worker._begin_attempt(bob_first).status == "running"  # Bob has not been served, so he goes ahead.
    assert worker._begin_attempt(alice_second).status == "running"  # Nobody else is waiting now.


def test_an_account_alone_in_the_queue_runs_back_to_back(accounts):
    alice, _ = accounts
    worker = RenderManager(queue_mode="worker")
    start = datetime.now(UTC) - timedelta(minutes=10)
    job(alice, "succeeded", start, start + timedelta(minutes=4))
    assert worker._begin_attempt(job(alice, "queued", start + timedelta(seconds=1))).status == "running"


def test_a_waiting_account_does_not_hold_back_someone_who_has_not_been_served_since(accounts):
    alice, bob = accounts
    worker = RenderManager(queue_mode="worker")
    start = datetime.now(UTC) - timedelta(minutes=10)
    job(alice, "succeeded", start, start + timedelta(minutes=1))  # Served before Bob queued.
    bob_first = job(bob, "queued", start + timedelta(minutes=2))
    alice_second = job(alice, "queued", start + timedelta(minutes=3))
    assert worker._begin_attempt(alice_second).status == "running"
    assert status(bob_first) == "queued"


def test_a_queued_render_says_how_many_are_ahead_without_revealing_whose(accounts, monkeypatch):
    from fastapi.testclient import TestClient

    from app import api_support
    from app.main import app

    alice, bob = accounts
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(manager, "_submit_local", lambda _job_id: None)
    monkeypatch.setattr(api_support, "render_manager", manager)
    origin = "https://studio.example.test"
    # The app's recovery loop treats a pretend "running" render as interrupted, so queue both of Bob's.
    with TestClient(app, base_url=origin, headers={"Origin": origin}) as client:
        start = datetime.now(UTC) - timedelta(minutes=5)
        job(bob, "queued", start)
        job(bob, "queued", start + timedelta(seconds=1))
        mine = job(alice, "queued", start + timedelta(seconds=2))
        login = client.post("/api/session/login", json={"username": "alice", "password": "alice password 123"})
        client.headers["X-CSRF-Token"] = login.json()["csrfToken"]
        response = client.get(f"/api/renders/{mine}").json()
    assert response["status"] == "queued"
    assert response["message"] == "Waiting for the render worker: 2 renders ahead of yours."
    assert "bob" not in str(response)
