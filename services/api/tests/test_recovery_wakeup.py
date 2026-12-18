"""Isolated tests for durable recovery, coalesced wakeups and bounded retry scheduling."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event
from time import monotonic
from unittest.mock import patch

import pytest

from app import db, main
from app.account_quotas import RenderAccountBusy
from app.config import reset_settings_cache
from app.models import RenderJobRecord
from app.render_cache import cache_lock
from app.rendering import RenderManager, RenderSubmission
from app.rendering import recovery_wakeup as scheduling
from app.rendering.models import _EXECUTION_LOCK
from app.schemas import NodeGraph, SceneConfig


@pytest.fixture
def make_manager(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + (tmp_path / "test.db").as_posix())
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "true")
    monkeypatch.setenv("MANIM_STUDIO_ARTIFACT_STORE", "local")
    reset_settings_cache()
    managers = []

    def make(mode="local"):
        manager = RenderManager(queue_mode=mode, max_workers=1)
        managers.append(manager)
        return manager

    yield make
    for manager in managers:
        manager.shutdown(wait=True)
    db.dispose_engines()


def create(manager, **kwargs):
    return manager.create(NodeGraph(), [], SceneConfig(), "# isolated render", **kwargs)


@contextmanager
def recovering(manager, target=main.recover_work):
    stop = manager.recovery_wakeup.stop_token()
    thread = threading.Thread(target=target, args=(stop,), name="test-recovery")
    with patch.object(main.api_support, "render_manager", manager):
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=3)
            assert not thread.is_alive()


def test_committed_enqueue_between_scan_and_wait_is_not_lost(make_manager):
    manager = make_manager()
    scanned, release, recovered, extra = (Event() for _ in range(4))
    original = manager.recover_queued
    scans = []

    def scan(stop):
        original(stop)
        scans.append(monotonic())
        if len(scans) == 1:
            scanned.set()
            release.wait(4)
        elif len(scans) > 2:
            extra.set()

    def submit(job_id):
        # Model a dropped direct dispatch. Verify both DB and source files are visible to the recovery thread.
        if threading.current_thread().name == "test-recovery":
            assert manager.get(job_id).status == "queued"
            assert (manager._job_dir(job_id) / "scene.py").read_text(encoding="utf-8") == "# isolated render"
            recovered.set()

    with patch.object(manager, "recover_queued", scan), patch.object(manager, "_submit_local", submit), recovering(manager):
        try:
            assert scanned.wait(4)
            create(manager)
        finally:
            release.set()
        assert recovered.wait(3)
        assert not extra.wait(.18)


def test_idle_scan_and_fallback_find_foreign_commits(make_manager, monkeypatch):
    assert scheduling.FALLBACK_SECONDS == 15
    monkeypatch.setattr(scheduling, "FALLBACK_SECONDS", .65)
    manager, foreign = make_manager(), make_manager()
    scanned, found = Event(), Event()
    with (
        patch.object(manager, "_recover_running", side_effect=lambda *_: scanned.set()),
        patch.object(manager, "_submit_local", side_effect=lambda *_: found.set()),
        patch.object(foreign, "_submit_local"),
        recovering(manager, manager.recover_until_stopped),
    ):
        assert scanned.wait(3)
        create(foreign)
        assert not found.wait(.12)  # This process has received no hint.
        assert found.wait(3)  # The DB, not the process-local hint, is authoritative.


def test_replay_rollback_and_terminal_cancel_do_not_wake_recovery(make_manager):
    manager = make_manager()
    wake = manager.recovery_wakeup
    submission = RenderSubmission("k" * 64, "h" * 64)
    with patch.object(manager, "_submit_local"):
        job = create(manager, submission=submission)
        observed = wake.checkpoint()
        assert create(manager, submission=submission).id == job.id
        assert wake.checkpoint() == observed
        with patch("pathlib.Path.write_text", side_effect=OSError("simulated write failure")), pytest.raises(OSError):
            create(manager)
        assert wake.checkpoint() == observed
        assert manager.cancel(job.id).status == "cancelled"
        assert wake.checkpoint() != observed
        observed = wake.checkpoint()
        assert manager.cancel(job.id).status == "cancelled"
        assert wake.checkpoint() == observed


def test_freed_slot_reloads_next_job_but_held_lease_does_not_spin(make_manager):
    manager = make_manager()
    with patch.object(manager, "_submit_local"):
        held, first, second = [create(manager) for _ in range(3)]
    began, release, finished, extra = (Event() for _ in range(4))
    ran = []
    sweeps = []
    original = manager.recover_queued

    def scan(stop):
        sweeps.append(monotonic())
        if len(sweeps) > 4:
            extra.set()
        original(stop)

    def run(job_id, *_):
        ran.append(job_id)
        if job_id == first.id:
            began.set()
            release.wait(4)
        manager._set_status(job_id, "failed", "test complete", only_queued=True)
        if job_id == second.id:
            finished.set()

    with (
        cache_lock(manager._job_dir(held.id), _EXECUTION_LOCK, 0) as lease,
        patch.object(manager, "_run", run),
        patch.object(manager, "recover_queued", scan),
        recovering(manager),
    ):
        assert lease
        try:
            assert began.wait(4)
            assert not finished.wait(.10)
        finally:
            release.set()
        assert finished.wait(3)
        assert not extra.wait(.12)
        assert ran == [first.id, second.id]


def test_celery_backoff_allows_later_jobs_and_refills_batches(make_manager):
    manager = make_manager("celery")
    with patch.object(manager, "_dispatch_celery"):
        jobs = [create(manager) for _ in range(35)]
    now = datetime.now(UTC)
    with db.session_scope() as session:
        for index, job in enumerate(jobs):
            row = session.get(RenderJobRecord, job.id)
            row.updated_at = now - timedelta(seconds=1) + timedelta(microseconds=index)
            if index < 17:
                # Oldest rows in backoff must not hide newer rows behind the 16-candidate batch.
                row.request_data = {**row.request_data, "dispatchAttempts": 3}
    observed = manager.recovery_wakeup.checkpoint()
    with (
        patch("app.celery_app.celery_app.send_task") as send,
        patch("app.rendering.dispatcher.datetime", wraps=datetime) as clock,
        patch.object(manager.recovery_wakeup, "retry_after", wraps=manager.recovery_wakeup.retry_after) as schedule,
    ):
        clock.now.return_value = now
        manager.recover_queued()
        assert schedule.called
        assert all(0 < call.args[0] <= 8 for call in schedule.call_args_list)
        assert send.call_count == 16
        assert manager.recovery_wakeup.checkpoint() != observed
        manager.recover_queued()
        assert [call.kwargs["args"][0] for call in send.call_args_list] == [job.id for job in jobs[17:]]
        manager.recover_queued()
        assert send.call_count == 18


def test_remote_deferred_cancel_does_not_hide_a_ready_job(make_manager):
    manager = make_manager("remote")
    with patch.object(manager, "_submit_local"):
        deferred, ready = create(manager), create(manager)
    with db.session_scope() as session:
        row = session.get(RenderJobRecord, deferred.id)
        row.status = "cancelled"
        row.cancel_requested = True
        row.request_data = {**row.request_data, "remoteCancelPending": True,
                            "remoteCancelRetryAt": (datetime.now(UTC) + timedelta(seconds=7)).isoformat()}
    with patch.object(manager, "_submit_local") as submit, patch.object(manager.recovery_wakeup, "retry_after") as retry:
        manager.recover_queued()
        assert 0 < retry.call_args.args[0] <= 7
        submit.assert_called_once_with(ready.id)



def test_busy_account_is_deferred_without_starving_other_work(make_manager):
    manager = make_manager()
    with patch.object(manager, "_submit_local"):
        blocked, ready = create(manager), create(manager)
    calls = []
    finished = Event()

    def run(job_id, *_):
        calls.append(job_id)
        if job_id == blocked.id:
            raise RenderAccountBusy
        manager._set_status(job_id, "failed", "test complete", only_queued=True)
        finished.set()

    with patch.object(manager, "_run", run), recovering(manager):
        assert finished.wait(4)
        assert manager.recovery_wakeup.deferred(blocked.id)
        assert calls == [blocked.id, ready.id]
        assert manager.get(blocked.id).status == "queued"
