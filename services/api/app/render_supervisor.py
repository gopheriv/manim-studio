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


def main() -> int:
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
