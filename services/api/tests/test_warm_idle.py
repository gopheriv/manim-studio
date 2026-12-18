"""Idle-only startup keeps optional hidden work away from active native operations."""
from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rendering import warm_pool
from app.warm_native import ADMIT, READY, WarmJob


class FakeTimer:
    def __init__(self, delay, callback, args):
        self.delay = delay
        self.callback = callback
        self.args = args
        self.cancelled = False
        self.daemon = False

    def start(self):
        assert self.daemon

    def cancel(self):
        self.cancelled = True

    def fire(self):
        # Even a canceled timer can have raced into the callback.
        self.callback(*self.args)


@pytest.fixture
def controlled(monkeypatch, tmp_path):
    timers = []

    def timer(*args):
        t = FakeTimer(*args)
        timers.append(t)
        return t

    # The pool's threads continue to be real and controllable; only its own timer is virtual.
    monkeypatch.setattr(warm_pool, "threading", SimpleNamespace(
        Lock=threading.Lock, Thread=threading.Thread, Timer=timer,
    ))
    monkeypatch.setattr(warm_pool, "warm_enabled", lambda queue_mode: queue_mode == "local")
    process = Mock(stdin=io.StringIO(), stdout=io.StringIO(READY + "\n"))
    process.poll.return_value = None
    spawn = Mock(return_value=process)
    monkeypatch.setattr(warm_pool.subprocess, "Popen", spawn)
    job = WarmJob(str(tmp_path), "media", "a" * 64, "-ql", "plain", False, False)
    return timers, process, spawn, job


def test_only_most_recent_timer_can_start_after_the_last_active_request(controlled, monkeypatch):
    timers, process, spawn, job = controlled
    p = warm_pool.WarmPool()
    monkeypatch.setattr(warm_pool, "capture_environment", lambda _: "a")
    monkeypatch.setattr(warm_pool, "_import_key", lambda environment: environment)
    published = threading.Event()
    original = p._notice_ready

    def observe(seat):
        try:
            original(seat)
        finally:
            published.set()

    monkeypatch.setattr(p, "_notice_ready", observe)
    try:
        p.prime("a", {})
        assert timers[0].delay == warm_pool.IDLE_GRACE_SECONDS
        with p.foreground():
            assert timers[0].cancelled
            # Timer callback raced with a new preview; no Python fork or Manim import.
            timers[0].fire()
            with p.foreground():
                p.prime("a", {})
            assert len(timers) == 1
            assert p.take("a", job, kind="render") is None
            spawn.assert_not_called()
        assert len(timers) == 2
        timers[0].fire()
        spawn.assert_not_called()
        timers[1].fire()
        assert published.wait(2) and p.ready
        with p.foreground():
            assert p.take("a", job, kind="preview") is process
            assert p.take("a", job, kind="preview") is None
        assert process.stdin.getvalue().encode() == ADMIT.encode("ascii") + job.wire()
        assert spawn.call_count == 1
    finally:
        p.close()


def test_foreground_retires_unready_standby_without_waiting_or_dispatching(controlled, monkeypatch):
    timers, process, spawn, job = controlled
    starting, acknowledge, finished = threading.Event(), threading.Event(), threading.Event()
    p = warm_pool.WarmPool()
    monkeypatch.setattr(warm_pool, "_import_key", lambda _: "a")

    class Control(io.StringIO):
        def readline(self, _limit):
            starting.set()
            assert acknowledge.wait(3)
            return READY + "\n"

    process.stdout = Control()
    original = p._notice_ready

    def observe(seat):
        try:
            original(seat)
        finally:
            finished.set()

    monkeypatch.setattr(p, "_notice_ready", observe)
    capture = Mock(side_effect=AssertionError("Don't fingerprint a retired standby."))
    monkeypatch.setattr(warm_pool, "capture_environment", capture)
    try:
        p.prime("a", {})
        timers[0].fire()
        assert starting.wait(2) and not p.ready
        with p.foreground():
            assert process.stdin.closed
            assert p.take("a", job, kind="preview") is None
            process.wait.assert_not_called()
            acknowledge.set()
            assert finished.wait(2) and not p.ready
        assert spawn.call_count == 1
        capture.assert_not_called()
    finally:
        acknowledge.set()
        p.close()


def test_slow_process_creation_does_not_block_the_next_job_or_survive_reopen(controlled):
    timers, process, spawn, job = controlled
    launching, unblock = threading.Event(), threading.Event()
    p = warm_pool.WarmPool()

    def create(*_args, **_kwargs):
        launching.set()
        assert unblock.wait(3)
        return process

    spawn.side_effect = create
    with ThreadPoolExecutor(max_workers=1) as executor:
        p.prime("a", {})
        pending = executor.submit(timers[0].fire)
        try:
            assert launching.wait(2)
            with p.foreground():
                assert p.take("a", job, kind="render") is None
                p.close()
                p.reopen()
        finally:
            unblock.set()
        pending.result(timeout=3)
    assert process.stdin.closed and process.stdout.closed
    assert not p.ready and p.standby_pid is None
    assert spawn.call_count == 1


def test_delayed_start_rechecks_queue_mode_and_invalidation_across_reopen(controlled):
    timers, _process, spawn, _job = controlled
    queue = ["local"]
    p = warm_pool.WarmPool(lambda: queue[0])
    p.prime("a", {})
    p.close()
    p.reopen()
    timers[0].fire()
    assert timers[0].cancelled
    p.prime("a", {})
    queue[0] = "remote"
    timers[1].fire()
    assert not p.ready
    p.close()
    spawn.assert_not_called()


def test_missing_ir_does_not_read_unavailable_environment(controlled, tmp_path):
    job_path = tmp_path
    identity = SimpleNamespace(ir_digest=None)
    assert warm_pool.warm_job_key("local", identity, "a" * 64, job_path) is None
