"""Matched loopback benchmark: 900ms polling vs SSE, including a real second Python writer.

Run with the API venv from services/api: python scripts/benchmark_render_events.py
Uses an isolated temporary database/volume. No Manim render, Redis or external network is required.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import socket
import sys
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from queue import Queue
from statistics import median
from time import monotonic, perf_counter, sleep
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def commit(job_id, message, *, terminal=False, notify=True):
    from sqlalchemy import update

    from app.db import session_scope
    from app.models import RenderJobRecord
    from app.rendering.events import notify_render_changed

    with session_scope() as session:
        session.execute(update(RenderJobRecord).where(RenderJobRecord.id == job_id).values(
            message=message, updated_at=datetime.now(UTC), status="cancelled" if terminal else "running"))
    committed = perf_counter()  # Durably committed; marker publication and client delivery are included.
    if notify:
        notify_render_changed(job_id)
    return committed


def other_process(pipe, job_id):
    from app.db import engine_for_url

    engine_for_url()  # Do not turn cold Python/worker startup into event latency.
    pipe.send("ready")
    while (work := pipe.recv()) is not None:
        message, notify = work
        pipe.send(commit(job_id, message, notify=notify))


def stream(url, received):
    import httpx

    with httpx.Client(trust_env=False, timeout=25) as client, client.stream("GET", url + "/events") as response:
        response.raise_for_status()
        pending = b""
        for chunk in response.iter_bytes():
            pending += chunk
            while b"\n\n" in pending:
                frame, pending = pending.split(b"\n\n", 1)
                if frame.startswith(b"event: status\n"):
                    status = json.loads(frame.split(b"\ndata: ", 1)[1])
                    received.put((status["message"], perf_counter(), len(frame) + 2))


def run(root):
    import httpx
    import uvicorn
    from sqlalchemy import event

    from app.db import dispose_engines, engine_for_url, session_scope
    from app.main import app
    from app.models import RenderJobRecord
    from app.rendering import events

    jid, now = str(uuid4()), datetime.now(UTC)
    with session_scope() as session:
        session.add(RenderJobRecord(id=jid, status="running", quality="low", created_at=now, updated_at=now,
                                    logs_path=str(root / "render.log"), request_data={"renderStage": "running"}))
    selects = []
    event.listen(engine_for_url(), "before_cursor_execute",
                 lambda _conn, _cur, stmt, *_: selects.append(1) if stmt.lstrip().lower().startswith("select")
                 and "from render_jobs" in stmt.lower() else None)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/api/renders/{jid}"
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error", access_log=False))
    server_thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    server_thread.start()
    ctx = mp.get_context("spawn")
    pipe, other = ctx.Pipe()
    writer = ctx.Process(target=other_process, args=(other, jid), daemon=True)
    writer.start()
    results = {}
    try:
        if not pipe.poll(60) or pipe.recv() != "ready":
            raise RuntimeError("The isolated writer failed to start.")
        with httpx.Client(trust_env=False) as client:
            assert client.get(url).status_code == 200
            prior = len(selects)
            sizes = []
            start = monotonic()
            for step in range(11):
                sleep(max(0, start + step * .9 - monotonic()))
                resp = client.get(url)
                assert resp.json()["status"] == "running"
                sizes.append(len(resp.content))
            results["idle_poll_9s"] = dict(http=11, selects=len(selects) - prior, bodyBytes=sum(sizes))

            delays = (.11, .63, .29, .78, .43)
            lag = []
            for i, delay in enumerate(delays):
                start = monotonic()
                sleep(delay)
                msg = f"poll-{i}"
                t = commit(jid, msg)
                sleep(max(0, start + .9 - monotonic()))
                assert client.get(url).json()["message"] == msg
                lag.append(1000 * (perf_counter() - t))
            results["poll_commit_lag_ms"] = [round(v, 2) for v in lag]
            commit(jid, None)

            received = Queue()
            prior = len(selects)
            reader = threading.Thread(target=stream, args=(url, received), daemon=True)
            reader.start()
            msg, _, body_bytes = received.get(timeout=12)
            assert msg is None
            sleep(9)
            assert received.empty()
            results["idle_sse_9s"] = dict(http=1, selects=len(selects) - prior, bodyBytes=body_bytes)
            for mode in ("same_process", "other_process"):
                lag = []
                for i, delay in enumerate(delays):
                    sleep(delay)
                    message = f"{mode}-{i}"
                    if mode == "same_process":
                        t = commit(jid, message)
                    else:
                        pipe.send((message, True))
                        t = pipe.recv()
                    msg, arrived, _ = received.get(timeout=10)
                    assert msg == message
                    lag.append(1000 * (arrived - t))
                results[mode + "_commit_lag_ms"] = [round(v, 2) for v in lag]
            pipe.send(("without_hint", False))
            committed = pipe.recv()
            msg, arrived, _ = received.get(timeout=10)
            assert msg == "without_hint"
            results["raw_db_write_no_hint_ms"] = round(1000 * (arrived - committed), 2)
            results["raw_db_reconcile_interval_ms"] = int(events.RECONCILE_SECONDS * 1000)
            commit(jid, "done", terminal=True)
            reader.join(timeout=10)
            assert not reader.is_alive()
        results["median_commit_lag_ms"] = {k: round(median(v), 2) for k, v in results.items() if isinstance(v, list)}
        print(json.dumps(results, indent=2), flush=True)
    finally:
        pipe.send(None)
        writer.join(timeout=10)
        server.should_exit = True
        server_thread.join(timeout=10)
        sock.close()
        dispose_engines()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="studio-render-events-") as tmp:
        os.environ.update(MANIM_STUDIO_DATA_DIR=tmp, DATABASE_URL="sqlite+pysqlite:///" + (Path(tmp) / "bench.db").as_posix(),
                          MANIM_STUDIO_ACCESS_MODE="local", MANIM_STUDIO_API_TOKEN="", MANIM_STUDIO_RENDER_QUEUE="local",
                          MANIM_STUDIO_ARTIFACT_STORE="local")
        run(Path(tmp))
