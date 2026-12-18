"""File-backed SQLite and process-local recovery: no external service or real user data."""

import json
import os
import sqlite3.dbapi2
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(tmp):
    db_file = Path(tmp) / "bench.sqlite"
    os.environ.update(
        DATABASE_URL="sqlite+pysqlite:///" + db_file.as_posix(),
        MANIM_STUDIO_DATA_DIR=tmp,
        MANIM_STUDIO_RENDER_QUEUE="local",
        MANIM_STUDIO_ACCESS_MODE="local",
        MANIM_STUDIO_AUTO_CREATE_SCHEMA="true",
        MANIM_STUDIO_ARTIFACT_STORE="local",
    )
    from sqlalchemy import event, text

    from app import db, main
    from app.schemas import NodeGraph, SceneConfig

    counts = Counter()
    physical = sqlite3.dbapi2.connect

    def connect(*a, **k):
        counts["connect"] += 1
        conn = physical(*a, **k)

        def trace(s):
            op = s.strip().upper()
            if op.startswith("PRAGMA JOURNAL_MODE=WAL"):
                counts["wal"] += 1
            if op.startswith("SELECT") and op != "SELECT 1":
                counts["select"] += 1

        conn.set_trace_callback(trace)
        return conn

    db.dispose_engines()
    with patch.object(sqlite3.dbapi2, "connect", connect):
        engine = db.engine_for_url()
        setup = dict(counts)
        counts.clear()
        trials = []
        for _ in range(7):
            t = time.perf_counter()
            for _ in range(32):
                with db.session_scope() as s:
                    s.execute(text("SELECT 42")).scalar_one()
            trials.append((time.perf_counter() - t) * 1000)
        dbs = dict(counts)
        manager = main.api_support.render_manager
        stop = threading.Event()
        idle = threading.Event()
        done = threading.Event()
        began = []
        committed = []
        noticed = []
        durations = []

        def sweeps():
            began.append(time.perf_counter())
            return real_pipeline()

        def recovery(s):
            t = time.perf_counter()
            real_recover(s)
            durations.append((time.perf_counter() - t) * 1000)
            idle.set()

        def observe_pending(jid):
            if threading.current_thread().name == "bench-recovery":
                noticed.append(time.perf_counter())
                done.set()

        def after(session):
            if threading.current_thread() is threading.main_thread():
                committed.append(time.perf_counter())

        real_pipeline = main.pipeline.recover_interrupted_runs
        real_recover = manager.recover_queued
        event.listen(db.StudioSession, "after_commit", after)
        try:
            with (
                patch.object(main.pipeline, "recover_interrupted_runs", sweeps),
                patch.object(manager, "recover_queued", recovery),
                patch.object(manager, "_submit_local", observe_pending),
            ):
                counts.clear()
                thread = threading.Thread(target=main.recover_work, args=(stop,), name="bench-recovery", daemon=True)
                thread.start()
                try:
                    assert idle.wait(10)
                    time.sleep(3.25)
                    idle_counts = dict(counts)
                    idle_count = len(began)
                    initial = list(durations)
                    manager.create(NodeGraph(nodes=[], edges=[]), [], SceneConfig(), "# isolated dispatch fixture")
                    assert done.wait(17)
                    enqueue_lag = (noticed[0] - committed[0]) * 1000
                finally:
                    stop.set()
                    # The application explicitly wakes the waiter during shutdown.
                    if hasattr(manager, "recovery_wakeup"):
                        manager.recovery_wakeup.notify()
                    thread.join(17)
                    assert not thread.is_alive()
        finally:
            event.remove(db.StudioSession, "after_commit", after)
            manager.shutdown(wait=True)
            db.dispose_engines()
    print(
        json.dumps(
            dict(
                pool=type(engine.pool).__name__,
                setup=setup,
                physicalConnections224=dbs.get("connect", 0),
                wal224=dbs.get("wal", 0),
                median32Ms=round(statistics.median(trials), 3),
                idle3250Selects=idle_counts.get("select", 0),
                sweeps=idle_count,
                medianIdleRenderSweepMs=round(statistics.median(initial), 3),
                delayedDirectDispatchMs=round(enqueue_lag, 3),
            )
        ),
        flush=True,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="manim-recovery-bench-") as tmp:
        run(tmp)
