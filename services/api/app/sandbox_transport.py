"""Run compiler-generated scenes in disposable Docker containers on a trusted Linux host.

The API and Celery worker use a private Unix socket. Only the host broker can
reach the Docker daemon. The protocol carries scene text, never a command, a
mount path, an image name, a credential, or a container option from the caller.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import select
import signal
import socket
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from shutil import copyfileobj
from uuid import uuid4

MAX_REQUEST = 8 * 1024 ** 2
MAX_OUTPUT = 256 * 1024 ** 2
ENTRY_LIMITS = {"render.log": 4 * 1024 ** 2, "output.mp4": 240 * 1024 ** 2, "native-labels.json": 8 * 1024 ** 2,
                "render-memory.json": 64 * 1024, "failure.json": 64 * 1024, "render-notes.json": 64 * 1024}
DONE = b"\nMANIM-STUDIO-EXIT:"
QUALITY = {"preview": "-ql", "production": "-qh"}
CGROUP = Path("/sys/fs/cgroup")
MEMORY_EVENTS = CGROUP / "memory.events"


def read_request(stream) -> tuple[bytes, dict]:
    raw = stream.readline(MAX_REQUEST + 1)
    if not raw.endswith(b"\n") or len(raw) > MAX_REQUEST:
        raise ValueError("Render request exceeds the sandbox input limit.")
    body = json.loads(raw)
    if not isinstance(body, dict) or set(body) != {"source", "quality", "timeout", "labels"}:
        raise ValueError("Invalid render request.")
    if (not isinstance(body["source"], str) or not isinstance(body["quality"], str) or body["quality"] not in QUALITY
            or type(body["timeout"]) is not int or not 1 <= body["timeout"] <= 600
            or (body["labels"] is not None and not isinstance(body["labels"], str))):
        raise ValueError("Invalid render input, quality or deadline.")
    return raw, body


def container_command(image: str, name: str) -> list[str]:
    return [
        "docker", "run", "--rm", "--interactive", "--pull=never", "--name", name,
        "--network=none", "--ipc=none", "--read-only", "--user=10001:10001", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=96", "--cpus=2", "--memory=2g", "--memory-swap=2g",
        "--log-driver=none", "--ulimit=nofile=512:512", "--ulimit=fsize=251658240:251658240",
        "--tmpfs=/work:rw,nosuid,nodev,noexec,size=512m,mode=0700,uid=10001,gid=10001",
        "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=192m,mode=1777",
        "--workdir=/work", "--entrypoint=python", image, "/app/app/sandbox_transport.py", "render",
    ]


class Broker(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, image: str, concurrency: int) -> None:
        if concurrency < 1:
            raise ValueError("Sandbox concurrency must be positive.")
        self.image = image
        self.slots = threading.BoundedSemaphore(concurrency)
        super().__init__(path, BrokerHandler)


class BrokerHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(10)
        process = None
        name = f"manim-job-{uuid4().hex}"
        status = 1
        if not self.server.slots.acquire(blocking=False):
            self.request.sendall(DONE + b"075")
            return
        try:
            raw, body = read_request(self.rfile)
            with tempfile.TemporaryFile() as payload:
                payload.write(raw)
                payload.seek(0)
                process = subprocess.Popen(container_command(self.server.image, name), stdin=payload,
                                           stdout=subprocess.PIPE, stderr=sys.stderr)
                status = self.transfer(process, time.monotonic() + body["timeout"] + 10)
        except (OSError, ValueError, TimeoutError, subprocess.TimeoutExpired):
            pass
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                # The CLI may have exited before a container could be removed.
                try:
                    subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=10, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                if process.stdout is not None:
                    process.stdout.close()
            self.server.slots.release()
        try:
            self.request.sendall(DONE + f"{max(0, status):03d}".encode())
        except OSError:
            pass  # The caller cancelled or its supervisor stopped.

    def transfer(self, process: subprocess.Popen, deadline: float) -> int:
        if process.stdout is None:
            raise RuntimeError("Render sandbox process has no stdout pipe.")
        transferred = 0
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.request, process.stdout], [], [], 0.25)
            if self.request in ready:
                raise ConnectionError("Render client disconnected.")
            if process.stdout in ready:
                chunk = os.read(process.stdout.fileno(), 64 * 1024)
                if not chunk:
                    return process.wait(timeout=max(0.1, deadline - time.monotonic()))
                transferred += len(chunk)
                if transferred > MAX_OUTPUT:
                    raise ValueError("Render exceeded its output limit.")
                self.request.sendall(chunk)
        raise TimeoutError("Container render exceeded its wall-clock limit.")


def oom_kills(memory_events: Path = MEMORY_EVENTS) -> int | None:
    try:
        found = re.search(rb"^oom_kill (\d+)$", memory_events.read_bytes(), re.MULTILINE)
    except OSError:
        return None
    return int(found.group(1)) if found else None


class MemoryProfile:
    """Sample the sandbox cgroup's memory during a render and keep the peak of each phase.

    rendering: ManimCE draws the frames and encodes them as it goes. encoding: from SceneFileWriter.finish, which
    the wrapper marks, the encoder flushes and the partial movies become one MP4. collecting: the sandbox streams
    the MP4 and log to the broker. memory.current counts the files in the sandbox's tmpfs too; memory.peak also
    catches spikes between samples.
    """

    def __init__(self, marker: Path, cgroup: Path = CGROUP, interval: float = 0.02) -> None:
        self.marker, self.cgroup, self.interval = marker, cgroup, interval
        self.phase = "rendering"
        self.peaks: dict[str, int] = {}
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._sample_until_done, daemon=True)

    def _read(self, name: str) -> int | None:
        try:
            return int((self.cgroup / name).read_text().split()[0])
        except (OSError, ValueError, IndexError):  # Missing on old kernels; memory.max can read "max".
            return None

    def sample(self) -> None:
        with self.lock:
            if self.phase == "rendering" and self.marker.exists():
                self.phase = "encoding"
            current = self._read("memory.current")
            if current is not None:
                self.peaks[self.phase] = max(self.peaks.get(self.phase, 0), current)

    def _sample_until_done(self) -> None:
        while not self.done.wait(self.interval):
            self.sample()

    def start(self) -> None:
        self.sample()
        self.thread.start()

    def collecting(self) -> None:
        self.sample()
        with self.lock:
            self.phase = "collecting"
        self.sample()

    def finish(self) -> dict:
        self.done.set()
        self.thread.join()
        self.sample()
        peak = self._read("memory.peak")
        return {"limitBytes": self._read("memory.max"),
                "peakBytes": peak if peak is not None else max(self.peaks.values(), default=None),
                "phases": self.peaks, "oomKills": oom_kills(self.cgroup / "memory.events"),
                "sampleMs": round(self.interval * 1000)}


def exit_note(status: int, movies: int, memory_events: Path = MEMORY_EVENTS) -> str | None:
    """Name the cause of a failed render that ManimCE did not explain itself: a kill by the sandbox's memory limit,
    another signal, or a run that ended without exactly one MP4."""
    if status == 0 and movies == 1:
        return None
    if oom_kills(memory_events):
        return "The render ran out of memory: it reached the sandbox's 2 GiB limit and was stopped."
    if status < 0:
        try:
            name = signal.Signals(-status).name
        except ValueError:
            name = f"signal {-status}"
        return f"ManimCE was stopped by {name}."
    if status == 0:
        return f"ManimCE finished but wrote {movies} MP4 files instead of one."
    return None


def memory_note(cgroup: Path = CGROUP, detail: bool = False) -> str | None:
    """The sandbox's peak memory against its limit; after a failure, also what still holds memory at exit."""
    mib = 1024 ** 2
    try:
        peak = int((cgroup / "memory.peak").read_text())
        limit = (cgroup / "memory.max").read_text().strip()
    except (OSError, ValueError):
        return None
    note = f"Sandbox memory peak: {peak // mib} MiB of {int(limit) // mib if limit.isdigit() else limit} MiB."
    if detail:
        try:
            stat = dict(line.split() for line in (cgroup / "memory.stat").read_text().splitlines() if line.count(" ") == 1)
            held = ", ".join(f"{name} {int(stat[name]) // mib} MiB" for name in ("anon", "shmem", "file", "kernel")
                             if stat.get(name, "").isdigit())
            note += f" At exit: {held}."
        except (OSError, ValueError):
            pass
    return note


def render_inside_container() -> int:
    _, body = read_request(sys.stdin.buffer)
    work = Path("/work")
    source = work / "scene.py"
    log = work / "render.log"
    media = work / "media"
    source.write_text(body["source"], encoding="utf-8")
    media.mkdir()
    labels = media / "label-plan.json"
    if body["labels"] is not None:
        labels.write_text(body["labels"], encoding="utf-8")
    command = [sys.executable, str(Path(__file__).with_name("native_label_capture.py")), str(media / "encoding.started"),
               str(labels) if labels.exists() else "", QUALITY[body["quality"]], "--silent", "--renderer", "cairo",
               "--format", "mp4", "--media_dir", str(media), "--disable_caching", str(source), "GeneratedScene"]
    profile = MemoryProfile(media / "encoding.started")
    profile.start()
    with log.open("wb") as stream:
        try:
            # The fixed seed makes every render of a scene the same; see renderer_environment().
            status = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                    env={**os.environ, "PYTHONHASHSEED": "0"},
                                    timeout=body["timeout"], check=False).returncode
        except subprocess.TimeoutExpired:
            stream.write(b"\nManimCE exceeded the sandbox wall-clock limit.\n")
            status = 124
    movies = list(media.glob("videos/scene/*/GeneratedScene.mp4"))
    failed = status != 0 or len(movies) != 1
    notes = [note for note in (exit_note(status, len(movies)), memory_note(detail=failed)) if note]
    if notes:
        with log.open("ab") as stream:
            stream.write(("\n" + "\n".join(notes) + "\n").encode())
    if len(movies) != 1 and status == 0:
        status = 1
    profile.collecting()
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        files = {"render.log": log, **{name: media / name for name in ("native-labels.json", "failure.json", "render-notes.json")}}
        if status == 0:
            files["output.mp4"] = movies[0]
        for name, path in files.items():
            if not path.is_file() or path.is_symlink() or path.stat().st_size > ENTRY_LIMITS[name]:
                continue
            archive.add(path, arcname=name, recursive=False)
        report = json.dumps(profile.finish()).encode()
        entry = tarfile.TarInfo("render-memory.json")
        entry.size = len(report)
        archive.addfile(entry, io.BytesIO(report))
    return status if status >= 0 else 1


BUSY = 75  # EX_TEMPFAIL: every sandbox slot stayed taken; the caller should try again later.
BUSY_WAIT_SECONDS = 120


def _exchange(path: str, raw: bytes, timeout: int):
    """Send one request; return the broker's reply as an open temporary file, or None if it had no free slot."""
    output = tempfile.TemporaryFile()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout + 20)
            connection.connect(path)
            connection.sendall(raw)
            while chunk := connection.recv(64 * 1024):
                output.write(chunk)
                if output.tell() > MAX_OUTPUT + len(DONE) + 3:
                    raise ValueError("Render exceeded its output limit.")
        size = output.tell()
        footer_size = len(DONE) + 3
        if size < footer_size:
            raise RuntimeError("The render sandbox did not report an exit status.")
        output.seek(-footer_size, os.SEEK_END)
        footer = output.read()
        if not footer.startswith(DONE) or not footer[-3:].isdigit():
            raise RuntimeError("The render sandbox sent an invalid exit status.")
        if size == footer_size:
            output.close()
            status = int(footer[-3:])
            if status == BUSY:  # Every slot is taken: the broker answers at once with this status and no output.
                return None
            # Any other bare status means the broker could not start the render (for example `docker run` failed).
            # That is not contention, so it fails now instead of being retried for two minutes.
            raise RuntimeError(f"The render sandbox could not start the render (status {status}).")
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise


def request_render(path: str, source: Path, media: Path, quality: str, timeout: int) -> int:
    labels = media / "label-plan.json"
    body = {"source": source.read_text(encoding="utf-8"), "quality": quality, "timeout": timeout,
            "labels": labels.read_text(encoding="utf-8") if labels.is_file() else None}
    raw = json.dumps(body).encode() + b"\n"
    if len(raw) > MAX_REQUEST:
        raise ValueError("Render request exceeds the sandbox input limit.")
    # Another render or preview may hold every slot for a moment (for example while the broker cleans up after a
    # worker that died); wait for one instead of failing the attempt.
    deadline = time.monotonic() + min(BUSY_WAIT_SECONDS, timeout)
    delay = 1.0
    while (output := _exchange(path, raw, timeout)) is None:
        if time.monotonic() + delay > deadline:
            print("The render sandbox stayed busy; no slot became free.", flush=True)
            return BUSY
        time.sleep(delay)
        delay = min(delay * 2, 8.0)
    with output:
        output.seek(-(len(DONE) + 3), os.SEEK_END)
        status = int(output.read()[-3:])
        output.seek(0)
        received = set()
        with tarfile.open(fileobj=output, mode="r|") as archive:
            for entry in archive:
                if (not entry.isfile() or entry.name not in ENTRY_LIMITS or entry.name in received
                        or not 0 <= entry.size <= ENTRY_LIMITS[entry.name]):
                    raise ValueError("The render sandbox returned an unexpected file.")
                received.add(entry.name)
                extracted = archive.extractfile(entry)
                if extracted is None:
                    raise ValueError("The render sandbox returned an unreadable archive entry.")
                if entry.name == "render.log":
                    copyfileobj(extracted, sys.stdout.buffer)
                    sys.stdout.buffer.flush()
                else:
                    with (media / entry.name).open("xb") as file:
                        copyfileobj(extracted, file)
        if status == 0 and "output.mp4" not in received:
            raise RuntimeError("The render sandbox did not return an MP4.")
        return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("socket")
    serve.add_argument("image")
    serve.add_argument("--gid", type=int, default=10001)
    serve.add_argument("--concurrency", type=int, default=2)
    client = commands.add_parser("client")
    client.add_argument("socket")
    client.add_argument("source", type=Path)
    client.add_argument("media", type=Path)
    client.add_argument("quality", choices=QUALITY)
    client.add_argument("timeout", type=int)
    commands.add_parser("render")
    args = parser.parse_args()
    if args.action == "render":
        return render_inside_container()
    if args.action == "client":
        return request_render(args.socket, args.source, args.media, args.quality, args.timeout)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", args.image):
        parser.error("the broker requires a locally built Docker image ID (sha256:...)")
    os.umask(0o117)
    with Broker(args.socket, args.image, args.concurrency) as broker:
        try:
            os.chown(args.socket, -1, args.gid)
            Path(args.socket).chmod(0o660)
            broker.serve_forever()
        finally:
            Path(args.socket).unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
