"""The worker's sandbox client waits for a free slot instead of failing a render on a busy broker."""
import io
import socket
import socketserver
import tarfile
import threading
from types import SimpleNamespace

import pytest

if not hasattr(socket, "AF_UNIX"):
    pytest.skip("The sandbox transport needs Unix sockets; Linux CI runs these tests.", allow_module_level=True)

from app import sandbox_transport  # noqa: E402


def finished_render() -> bytes:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w|") as tar:
        for name, data in (("render.log", b"rendered\n"), ("output.mp4", b"\x00\x00\x00\x18ftyp" + b"0" * 64),
                           ("render-memory.json", b'{"peakBytes": 1}')):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return archive.getvalue() + sandbox_transport.DONE + b"000"


def broker(path, busy_replies: int):
    calls = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.rfile.readline()
            calls.append(1)
            busy = len(calls) <= busy_replies
            self.request.sendall(sandbox_transport.DONE + b"075" if busy else finished_render())

    server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, calls


def test_a_silent_sandbox_failure_names_its_cause(tmp_path):
    events = tmp_path / "memory.events"
    events.write_text("low 0\nhigh 0\nmax 3\noom 1\noom_kill 1\n")
    assert "out of memory" in sandbox_transport.exit_note(-9, 0, events)
    events.write_text("low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n")
    assert sandbox_transport.exit_note(-11, 0, events) == "ManimCE was stopped by SIGSEGV."
    assert sandbox_transport.exit_note(-25, 0, tmp_path / "missing") == "ManimCE was stopped by SIGXFSZ."
    assert sandbox_transport.exit_note(0, 2, events) == "ManimCE finished but wrote 2 MP4 files instead of one."
    assert sandbox_transport.exit_note(0, 1, events) is None
    assert sandbox_transport.exit_note(1, 0, events) is None  # ManimCE explains its own errors.


def test_the_memory_profile_keeps_the_peak_of_rendering_encoding_and_collecting(tmp_path):
    cgroup = tmp_path / "cgroup"
    cgroup.mkdir()
    (cgroup / "memory.max").write_text("2147483648\n")
    (cgroup / "memory.events").write_text("low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n")
    marker = tmp_path / "encoding.started"

    def current(value: int) -> None:
        (cgroup / "memory.current").write_text(f"{value}\n")

    profile = sandbox_transport.MemoryProfile(marker, cgroup, interval=60)  # Sampled by hand below.
    current(100)
    profile.start()
    current(900)
    profile.sample()
    current(400)
    profile.sample()
    marker.touch()
    current(600)
    profile.sample()
    current(150)
    profile.collecting()  # The last encoding sample, then collecting.
    current(120)
    report = profile.finish()
    assert report == {"limitBytes": 2147483648, "peakBytes": 900, "oomKills": 0, "sampleMs": 60000,
                      "phases": {"rendering": 900, "encoding": 600, "collecting": 150}}

    (cgroup / "memory.peak").write_text("950\n")  # The kernel's peak also catches spikes between samples.
    (cgroup / "memory.max").write_text("max\n")
    profile = sandbox_transport.MemoryProfile(marker, cgroup, interval=60)
    profile.start()
    report = profile.finish()
    assert (report["peakBytes"], report["limitBytes"], report["phases"]) == (950, None, {"encoding": 120})


def test_the_render_log_states_the_sandbox_memory_peak(tmp_path):
    mib = 1024 ** 2
    (tmp_path / "memory.peak").write_text(f"{1900 * mib}\n")
    (tmp_path / "memory.max").write_text(f"{2048 * mib}\n")
    (tmp_path / "memory.stat").write_text(f"anon {5 * mib}\nfile {300 * mib}\nkernel {40 * mib}\nshmem {700 * mib}\n")
    assert sandbox_transport.memory_note(tmp_path) == "Sandbox memory peak: 1900 MiB of 2048 MiB."
    assert sandbox_transport.memory_note(tmp_path, detail=True) == (
        "Sandbox memory peak: 1900 MiB of 2048 MiB. At exit: anon 5 MiB, shmem 700 MiB, file 300 MiB, kernel 40 MiB.")
    assert sandbox_transport.memory_note(tmp_path / "missing") is None


@pytest.fixture
def scene(tmp_path):
    (tmp_path / "scene.py").write_text("from manim import *\n")
    media = tmp_path / "media"
    media.mkdir()
    return tmp_path / "scene.py", media


def test_a_busy_broker_is_waited_out_and_the_render_completes(tmp_path, scene, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(sandbox_transport, "time", SimpleNamespace(  # Only the client's clock; the broker thread keeps time.
        monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))
    server, calls = broker(tmp_path / "broker.sock", busy_replies=2)
    try:
        status = sandbox_transport.request_render(str(tmp_path / "broker.sock"), *scene, "preview", 30)
    finally:
        server.shutdown()
    assert status == 0 and len(calls) == 3
    assert (scene[1] / "output.mp4").is_file()
    assert (scene[1] / "render-memory.json").read_bytes() == b'{"peakBytes": 1}'


def test_a_broker_that_stays_busy_returns_the_busy_code_not_a_manim_failure(tmp_path, scene, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(sandbox_transport, "time", SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))
    server, calls = broker(tmp_path / "broker.sock", busy_replies=1000)
    try:
        status = sandbox_transport.request_render(str(tmp_path / "broker.sock"), *scene, "preview", 30)
    finally:
        server.shutdown()
    assert status == sandbox_transport.BUSY and 3 <= len(calls) < 20
    assert not (scene[1] / "output.mp4").exists()


def test_the_worker_knows_the_busy_code():
    from app.rendering import SANDBOX_BUSY

    assert SANDBOX_BUSY == sandbox_transport.BUSY


def bare_status_broker(path, status: bytes):
    calls = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.rfile.readline()
            calls.append(1)
            self.request.sendall(sandbox_transport.DONE + status)

    server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, calls


@pytest.mark.parametrize("status", [b"125", b"001"])
def test_a_broker_that_cannot_start_a_render_fails_at_once_instead_of_waiting(tmp_path, scene, monkeypatch, status):
    slept = []
    monkeypatch.setattr(sandbox_transport, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=slept.append))
    server, calls = bare_status_broker(tmp_path / "broker.sock", status)
    try:
        with pytest.raises(RuntimeError, match=f"could not start the render \\(status {int(status)}\\)"):
            sandbox_transport.request_render(str(tmp_path / "broker.sock"), *scene, "preview", 30)
    finally:
        server.shutdown()
    assert len(calls) == 1 and slept == []


def test_a_missing_broker_socket_fails_at_once(tmp_path, scene, monkeypatch):
    slept = []
    monkeypatch.setattr(sandbox_transport, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=slept.append))
    with pytest.raises(OSError):
        sandbox_transport.request_render(str(tmp_path / "absent.sock"), *scene, "preview", 30)
    assert slept == []
