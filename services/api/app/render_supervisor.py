"""Keep a native render tied to its worker's lifetime via a private pipe."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from process_lock import cache_lock


def _stop_renderer(process: subprocess.Popen) -> None:
    if os.name == "nt":
        taskkill = Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"
        try:
            subprocess.run([str(taskkill), "/T", "/F", "/PID", str(process.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)
        except (OSError, subprocess.SubprocessError):
            if process.poll() is None:
                process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=5)



def _standby(key: str, startup_seconds: int, idle_seconds: int) -> int:
    """Supervise *one* preloaded child. The same EOF cancellation/tree kill and native lock
    as the cold path apply. The job crosses a private pipe; there is no listener to expose.
    """
    import queue
    import tempfile
    import time

    from warm_native import ADMIT, MAX_MESSAGE, WarmJob

    stopped = threading.Event()
    inbox: queue.SimpleQueue[bytes] = queue.SimpleQueue()
    admitted = threading.Event()

    def receive() -> None:
        try:
            if sys.stdin.buffer.read(1) != ADMIT.encode("ascii"):
                return
            admitted.set()
            line = sys.stdin.buffer.readline(MAX_MESSAGE + 1)
            if line and len(line) <= MAX_MESSAGE and line.endswith(b"\n"):
                inbox.put(line)
                os.read(sys.stdin.fileno(), 1)  # parent closes the pipe on death, shutdown or cancellation
        finally:
            stopped.set()

    threading.Thread(target=receive, daemon=True).start()
    deadline = time.monotonic() + startup_seconds
    while not admitted.wait(.1):
        if stopped.is_set() or time.monotonic() >= deadline:
            return 1
    with tempfile.TemporaryDirectory(prefix="manim-standby-") as neutral:
        if stopped.is_set():
            return 1
        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("warm_native.py"))], cwd=neutral, stdin=subprocess.PIPE,
            start_new_session=os.name != "nt",
        )
        try:
            born = time.monotonic()
            while not stopped.is_set() and child.poll() is None:
                age = time.monotonic() - born
                if age >= idle_seconds or (age >= startup_seconds and not (Path(neutral) / ".ready").is_file()):
                    return 1
                try:
                    line = inbox.get(timeout=.1)
                except queue.Empty:
                    continue
                job = WarmJob.decode(line)
                with cache_lock(Path(job.directory), key, 10) as acquired:
                    if not acquired or stopped.is_set():
                        return 1
                    if child.stdin is None:
                        return 1
                    try:
                        child.stdin.write(line)
                        child.stdin.close()
                        while child.poll() is None:
                            if stopped.wait(.1):
                                return 1
                        return child.returncode
                    finally:
                        # Recovery acquires this same lock; do not release it while the old
                        # process tree can still write the attempt's media or logs.
                        if child.poll() is None:
                            _stop_renderer(child)
            return 1
        finally:
            if child.poll() is None:
                _stop_renderer(child)
            if child.stdin is not None:
                child.stdin.close()


def main() -> int:
    if sys.argv[1:2] == ["--standby"]:
        return _standby(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    directory, key, *command = sys.argv[1:]
    stopped = threading.Event()

    def watch_parent() -> None:
        try:
            # An unbuffered read avoids a buffered stream lock during interpreter shutdown.
            os.read(sys.stdin.fileno(), 1)
        finally:
            stopped.set()

    threading.Thread(target=watch_parent, daemon=True).start()
    with cache_lock(Path(directory), key, 10) as acquired:
        if not acquired or stopped.is_set():
            return 1
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=os.name != "nt")
        try:
            while process.poll() is None:
                if stopped.wait(.1):
                    _stop_renderer(process)
                    print("Render supervisor stopped the native renderer after its worker disconnected.")
                    return 1
            return process.returncode
        finally:
            if process.poll() is None:
                _stop_renderer(process)


if __name__ == "__main__":
    raise SystemExit(main())
