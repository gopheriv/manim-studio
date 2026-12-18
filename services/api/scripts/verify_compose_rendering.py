"""Verify the deployed rendering path using a disposable Linux Compose project."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from queue import Queue
from urllib.request import Request, urlopen
from uuid import uuid4

REPO = Path(__file__).resolve().parents[3]
SMOKE_OVERRIDE = """services:
  api:
    ports: !reset []
  web:
    ports: !override
      - "127.0.0.1::8080"
"""
SCENE = {
    "graph": {
        "nodes": [{"id": "dot", "componentId": "geometry.dot"},
                  {"id": "draw", "componentId": "animation.create"}],
        "edges": [{"id": "target", "source": "dot", "target": "draw"}],
    },
    "timeline": [{"id": "reveal", "nodeId": "draw", "start": 0, "duration": .5}],
    "scene": {"pixelWidth": 320, "pixelHeight": 180, "frameRate": 12},
}

# Run inside the API container: the app must connect as manim_app, which cannot change the schema.
DB_ROLE_PROBE = """
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from app.db import engine_for_url
with engine_for_url().connect() as connection:
    user, superuser = connection.execute(text("SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user")).one()
    try:
        connection.execute(text("CREATE TABLE privilege_probe (id int)"))
        refused = False
    except ProgrammingError as error:
        refused = "permission denied" in str(error)
print(user, superuser, refused)
"""

# Run inside the isolated worker container before submitting the second job.
INTERRUPT_WORKER = """
import os
import signal
import time
from pathlib import Path
from uuid import UUID

def parent_pid(process):
    for line in (process / 'status').read_text().splitlines():
        if line.startswith('PPid:'):
            return int(line.split()[1])
    raise RuntimeError(f'Missing parent for {process}')

proc = Path('/proc')
print('armed', flush=True)
deadline = time.monotonic() + 90
while time.monotonic() < deadline:
    for process in proc.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            command = (process / 'cmdline').read_bytes().split(b'\\0')
            if command[1:2] != [b'/app/app/render_supervisor.py']:
                continue
            job = Path(os.fsdecode(command[2]))
            if job.parent != Path('/app/data/renders'):
                raise RuntimeError(f'Unexpected render job directory {job}')
            job_id = UUID(job.name)
            children = process / 'task' / process.name / 'children'
            if not children.read_text().strip():
                continue
            worker = parent_pid(process)
            worker_path = proc / str(worker)
            if worker <= 1 or worker_path.stat().st_uid != os.getuid():
                raise RuntimeError('Render supervisor is outside the expected Celery prefork child')
            celery_pid = parent_pid(worker_path)
            celery = proc / str(celery_pid)
            if celery_pid <= 1 or parent_pid(celery) != 1 or b'celery' not in (celery / 'cmdline').read_bytes():
                raise RuntimeError('Pool process is outside the expected Celery worker')
            os.kill(worker, signal.SIGKILL)
            print(job_id, flush=True)
            raise SystemExit(0)
        except (FileNotFoundError, ProcessLookupError):
            continue
    time.sleep(.025)
raise RuntimeError('No live native renderer was found in the worker container')
"""


def wait_for(check, description: str, timeout: int):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, subprocess.CalledProcessError) as error:
            last_error = error
        time.sleep(.5)
    raise TimeoutError(description) from last_error


def sign_in_burst(base: str) -> dict:
    """POST sign-in faster than the ingress allows (10/min, burst 5) and return the first rejection."""
    from urllib.error import HTTPError

    for _ in range(12):
        attempt = Request(base + "/api/session/login", data=b'{"username":"probe","password":"probe"}',
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(attempt, timeout=20):
                pass
        except HTTPError as error:
            if error.code == 429:
                return {"status": 429, "retry_after": error.headers.get("Retry-After"),
                        "detail": json.loads(error.read() or b"{}").get("detail", "")}
    return {"status": "never limited"}


def request(url: str, *, key: str | None = None, binary: bool = False):
    if key is not None:
        url = Request(url, data=json.dumps(SCENE).encode(),
                      headers={"Content-Type": "application/json", "Idempotency-Key": key})
    with urlopen(url, timeout=20) as response:
        body = response.read()
    return body if binary else json.loads(body)


def verified_video(base: str, job_id: str, attempt: int) -> dict:
    def terminal_job():
        job = request(f"{base}/api/renders/{job_id}")
        return job if job["status"] in {"succeeded", "failed", "cancelled"} else None

    job = wait_for(terminal_job, f"Render {job_id} did not complete", 360)
    if job["stage"] != "completed" or job["attempt"] != attempt:
        raise AssertionError((job, request(base + job["logsUrl"])))
    manifest = request(base + job["manifestUrl"])
    video = request(base + job["artifactUrl"], binary=True)
    verification = manifest["verification"]
    assert manifest["jobId"] == job_id and verification["decoded"]
    assert (verification["width"], verification["height"]) == (320, 180)
    assert verification["sha256"] == hashlib.sha256(video).hexdigest()
    return job


def interrupt_render(compose_command: list[str], env: dict[str, str], base: str) -> str:
    command = [*compose_command, "exec", "-T", "render-worker", "python", "-c", INTERRUPT_WORKER]
    with subprocess.Popen(command, cwd=REPO, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as watcher:
        first_line: Queue[str] = Queue()
        threading.Thread(target=lambda: first_line.put(watcher.stdout.readline()), daemon=True).start()
        try:
            assert first_line.get(timeout=20).strip() == "armed", "The worker interruption probe did not start"
            job = request(base + "/api/renders", key="compose-prefork-interruption")
            output, _ = watcher.communicate(timeout=100)
            assert watcher.returncode == 0 and output.strip() == job["id"], output
            return job["id"]
        finally:
            if watcher.poll() is None:
                watcher.kill()


def main() -> None:
    os_type = subprocess.check_output(["docker", "info", "--format", "{{.OSType}}"], text=True, timeout=20)
    if os_type.strip() != "linux":
        raise RuntimeError("A Linux Docker daemon is required")
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(("MANIM_STUDIO_", "POSTGRES_", "AWS_")) and name != "OPENAI_API_KEY"}
    with tempfile.TemporaryDirectory(prefix="math2motion-compose-") as scratch:
        directory = Path(scratch)
        override = directory / "smoke.yml"
        override.write_text(SMOKE_OVERRIDE, encoding="utf-8")
        env_file = directory / "test.env"
        env_file.touch()
        project = f"m2m-verify-{uuid4().hex[:12]}"
        compose_command = ["docker", "compose", "-p", project, "--env-file", str(env_file),
                           "-f", str(REPO / "docker-compose.yml"), "-f", str(override)]

        def compose(*args: str, capture: bool = False, check: bool = True, timeout: int = 45) -> str:
            result = subprocess.run([*compose_command, *args], cwd=REPO, env=env, check=check,
                                    stdout=subprocess.PIPE if capture else None, text=True, timeout=timeout)
            return result.stdout.strip() if capture else ""

        def redis_queue_has_job() -> bool:
            return compose("exec", "-T", "redis", "redis-cli", "LLEN", "manim-renders", capture=True) == "1"

        try:
            compose("up", "-d", "--build", "db", "redis", "qdrant", "api", "web", timeout=1500)
            host_port = compose("port", "web", "8080", capture=True)
            assert host_port.startswith("127.0.0.1:"), host_port
            base = f"http://{host_port}"
            health = wait_for(lambda: request(base + "/api/health"), "Web proxy did not reach the API", 90)
            assert health["databaseReady"] and health["manimCE"] and health["ffmpeg"], health
            ready = request(base + "/api/ready")
            assert ready == {"status": "ready", "databaseReady": True, "brokerReady": True}, ready
            role = compose("exec", "-T", "api", "python", "-c", DB_ROLE_PROBE, capture=True).splitlines()[-1]
            assert role == "manim_app False True", f"The API must run as the restricted manim_app role: {role}"
            print("The API runs as manim_app, which can use rows but not change the schema.", flush=True)
            limited = sign_in_burst(base)
            assert limited["status"] == 429 and limited["retry_after"] == "6" and "sign-in attempts" in limited["detail"], limited
            print("nginx limits sign-in attempts per client at the ingress.", flush=True)

            compose("stop", "redis")
            queued = request(base + "/api/renders", key="compose-redis-restart")
            assert queued["stage"] == "queued", queued
            job_url = f"{base}/api/renders/{queued['id']}"
            wait_for(lambda: "reconnect" in (request(job_url)["message"] or ""),
                     "The API did not record a failed Redis connection", 45)
            compose("start", "redis")
            wait_for(redis_queue_has_job, "The API did not publish the queued render", 45)
            compose("restart", "redis")
            wait_for(redis_queue_has_job, "Redis did not restore the queued render", 30)

            compose("up", "-d", "--build", "--no-deps", "render-worker", timeout=1500)
            worker = compose("ps", "-q", "render-worker", capture=True)
            assert worker
            verify_isolation(worker)
            verified_video(base, queued["id"], 1)
            print("Redis restart preserved the queued render and its verified MP4.", flush=True)

            interrupted_id = interrupt_render(compose_command, env, base)
            completed = verified_video(base, interrupted_id, 2)
            replay = request(base + "/api/renders", key="compose-prefork-interruption")
            assert replay["id"] == interrupted_id and replay["stage"] == "completed", replay
            logs = request(base + completed["logsUrl"])["logs"]
            assert logs.index("stopped the native renderer") < logs.index("renderer, attempt 2")
            assert compose("ps", "-q", "render-worker", capture=True) == worker
            print("The Linux prefork worker recovered the original job and verified attempt two.", flush=True)
        except Exception:
            compose("logs", "--no-color", "--tail", "80", check=False)
            raise
        finally:
            compose("down", "--volumes", "--remove-orphans", timeout=90)


def verify_isolation(container_id: str) -> None:
    def inspect(template: str) -> str:
        return subprocess.check_output(["docker", "inspect", "--format", template, container_id],
                                       text=True, timeout=20).strip()

    assert inspect("{{.Config.User}}") == "10001:10001"
    assert inspect("{{.HostConfig.ReadonlyRootfs}}") == "true"
    assert inspect("{{.HostConfig.Init}}") == "true"
    status = subprocess.check_output(["docker", "exec", container_id, "cat", "/proc/1/status"], text=True, timeout=20)
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    assert int(fields["CapEff"], 16) == 0 and fields["NoNewPrivs"].strip() == "1"
    networks = json.loads(inspect("{{json .NetworkSettings.Networks}}"))
    network, = networks
    internal = subprocess.check_output(["docker", "network", "inspect", "--format", "{{.Internal}}", network],
                                       text=True, timeout=20)
    assert internal.strip() == "true"


if __name__ == "__main__":
    main()
