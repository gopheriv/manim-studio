"""Check quotas, interruptions and worker recovery on a disposable, loopback-only Linux hosted stack.

Run on the Docker host with a fresh disposable account (it must own no projects):

    python3 services/api/scripts/verify_hosted_recovery.py https://localhost:8453 m2m-relcheck \\
        --accounts /srv/m2m/relcheck/accounts.json --account quota \\
        --ca-file /srv/m2m/relcheck/tls/site.crt --evidence recovery-evidence.json

The evidence file lists each check with its result and timings. It contains no credentials.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import socket
import ssl
import struct
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from verify_compose_rendering import INTERRUPT_WORKER, SCENE, wait_for

MIB = 1024 ** 2
LONG_SCENE = deepcopy(SCENE)
LONG_SCENE["scene"] = {"pixelWidth": 1920, "pixelHeight": 1080, "frameRate": 30, "quality": "production"}
LONG_SCENE["timeline"][0]["duration"] = 8
TERMINAL = {"succeeded", "failed", "cancelled"}
# Rate-limit refusals start with "Too many" ("Too many requests...", "Too many sign-in attempts...", "Too many render or
# preview requests..."); quota refusals never do.
RATE_LIMITED = re.compile(rb'"detail":\s*"Too many ')  # The API's limiter writes `"detail": "…"` with a space.

# Behind the HTTPS proxy every account shares the API's per-client limiter bucket, so a check can be
# rate limited by its own earlier requests. Waits are counted and reported rather than hidden.
RATE_LIMIT_WAITS: list[dict] = []
# Lists every MP4 and leftover attempt directory for one job in the shared data volume.
# Every render's sandbox memory peak in this stack, from the line the sandbox appends to each render log.
MEMORY_PEAKS = """
import json
from pathlib import Path
peaks = {}
for log in Path('/app/data/renders').glob('*/render.log'):
    lines = [line.strip() for line in log.read_text(errors='replace').splitlines() if line.startswith('Sandbox memory')]
    if lines:
        peaks[log.parent.name] = lines
print(json.dumps(peaks))
"""
JOB_FILES = """
import json, sys
from pathlib import Path
root = Path('/app/data')
job = sys.argv[1]
attempts = {str(d): sum(f.stat().st_size for f in d.rglob('*') if f.is_file())
            for d in (root / 'renders' / job).glob('media-*')}
print(json.dumps({'mp4': sorted(str(p) for p in root.rglob('*.mp4') if job in p.parts), 'attempts': attempts}))
"""
# Asset IDs that still hold bytes; deleting an asset may leave its empty directory behind.
PROJECT_FILES = """
import json, sys
from pathlib import Path
assets = Path('/app/data/projects') / sys.argv[1] / 'assets'
print(json.dumps(sorted({p.parent.name for p in assets.rglob('*') if p.is_file()}) if assets.is_dir() else []))
"""
TEMPORARY_UPLOADS = "import glob, json; print(json.dumps(glob.glob('/tmp/manim-studio-asset-*')))"


def docker(*arguments: str, timeout: int = 40) -> str:
    return subprocess.check_output(["docker", *arguments], text=True, timeout=timeout).strip()


class StagingAccount:
    def __init__(self, origin: str, username: str, password: str, context: ssl.SSLContext) -> None:
        self.origin = origin
        self.username = username
        self.context = context
        self.headers = {"Origin": origin, "Content-Type": "application/json"}
        status, headers, response = self.call("/api/session/login", {"username": username, "password": password})
        assert status == 200, "Could not sign in to the provisioned staging account."
        self.cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.headers["Cookie"] = self.cookie
        self.headers["X-CSRF-Token"] = json.loads(response)["csrfToken"]

    def call(self, path: str, data: dict | None = None, *, key: str | None = None, method: str | None = None,
             body: bytes | None = None, content_type: str | None = None, timeout: int = 60):
        headers = dict(self.headers)
        if key is not None:
            headers["Idempotency-Key"] = key
        if content_type is not None:
            headers["Content-Type"] = content_type
        payload = body if body is not None else (json.dumps(data).encode() if data is not None else None)
        for _ in range(4):
            request = Request(self.origin + path, payload, headers, method=method)
            try:
                with urlopen(request, context=self.context, timeout=timeout) as response:
                    return response.status, response.headers, response.read()
            except HTTPError as error:
                result = error.code, error.headers, error.read()
            if result[0] != 429 or not RATE_LIMITED.search(result[2]):
                return result
            wait = min(65, int(result[1].get("Retry-After", "5")))
            RATE_LIMIT_WAITS.append({"path": path, "seconds": wait})
            time.sleep(wait)
        return result

    def get(self, path: str) -> dict | list:
        status, _, body = self.call(path)
        assert status == 200, (path, status)
        return json.loads(body)

    def upload(self, project_id: str, name: str, size: int):
        boundary = uuid4().hex
        body = b"".join([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                         "Content-Type: application/octet-stream\r\n\r\n".encode(), b"\0" * size,
                         f"\r\n--{boundary}--\r\n".encode()])
        return self.call(f"/api/projects/{project_id}/assets", body=body, timeout=300,
                         content_type=f"multipart/form-data; boundary={boundary}")

    def interrupted_upload(self, project_id: str, size: int, sent_fraction: float = .5) -> int:
        """Send part of a multipart upload over TLS, then reset the connection."""
        boundary = uuid4().hex
        head = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="interrupted.bin"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n").encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        target = urlsplit(self.origin)
        request = (f"POST /api/projects/{project_id}/assets HTTP/1.1\r\nHost: {target.netloc}\r\n"
                   f"Origin: {self.origin}\r\nCookie: {self.cookie}\r\nX-CSRF-Token: {self.headers['X-CSRF-Token']}\r\n"
                   f"Content-Type: multipart/form-data; boundary={boundary}\r\n"
                   f"Content-Length: {len(head) + size + len(tail)}\r\nConnection: close\r\n\r\n").encode()
        raw = socket.create_connection((target.hostname, target.port or 443), timeout=30)
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        connection = self.context.wrap_socket(raw, server_hostname=target.hostname)
        sent = 0
        try:
            connection.sendall(request + head)
            chunk = b"\0" * MIB
            while sent < size * sent_fraction:
                connection.sendall(chunk)
                sent += len(chunk)
        finally:
            connection.close()  # SO_LINGER 0 sends a reset instead of finishing the body.
        return sent


class Host:
    """Docker-side observations of one Compose project."""

    def __init__(self, project: str) -> None:
        self.project = project
        self.worker = f"{project}-render-worker-1"
        self.api = f"{project}-api-1"
        self.db = f"{project}-db-1"
        for container in (self.worker, self.api, self.db):
            label = docker("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}', container)
            assert label == project, f"{container} is not part of {project}"

    def env(self, container: str, name: str, default: str) -> str:
        values = json.loads(docker("inspect", "--format", "{{json .Config.Env}}", container))
        return next((item.split("=", 1)[1] for item in values if item.startswith(f"{name}=")), default)

    def sandboxes(self, all_states: bool = False) -> list[str]:
        return docker("ps", *(["-a"] if all_states else []), "-q", "--filter", "name=manim-job-").split()

    def python(self, container: str, script: str, *arguments: str) -> object:
        return json.loads(docker("exec", container, "python", "-c", script, *arguments))

    def sql(self, query: str, **variables: str) -> str:
        user, database = self.env(self.db, "POSTGRES_USER", "manim"), self.env(self.db, "POSTGRES_DB", "manim_studio")
        options = [item for name, value in variables.items() for item in ("-v", f"{name}={value}")]
        return subprocess.run(["docker", "exec", "-i", self.db, "psql", "-U", user, "-d", database, "-tA", "-v",
                               "ON_ERROR_STOP=1", *options], input=query, text=True, capture_output=True,
                              check=True, timeout=40).stdout.strip()

    def mentions(self, container: str, text: str, limit: int = 25) -> list[str]:
        """Recent log lines of one container that mention a job, for failure evidence."""
        result = subprocess.run(["docker", "logs", "--since", "15m", container], capture_output=True, text=True,
                                timeout=60)
        return [line[-300:] for line in (result.stdout + result.stderr).splitlines() if text in line][-limit:]

    def sandbox_memory(self, job_id: str, attempt: int) -> dict | None:
        """The worker's render_memory event for one attempt: the sandbox's memory peak per phase, in bytes."""
        result = subprocess.run(["docker", "logs", "--since", "15m", self.worker], capture_output=True, text=True,
                                timeout=60)
        for line in reversed((result.stdout + result.stderr).splitlines()):
            if '"event":"render_memory"' in line and job_id in line:
                event = json.loads(line[line.index("{"):])
                if event.get("job_id") == job_id and event.get("attempt") == attempt:
                    return {key: value for key, value in event.items() if key not in {"event", "job_id", "attempt"}}
        return None

    def events(self, since: float) -> list[str]:
        """Container deaths, kills and OOM kills since a time, and the kernel's OOM lines, for failure evidence."""
        result = subprocess.run(["docker", "events", "--since", f"{since:.0f}", "--until", f"{time.time():.0f}",
                                 "--filter", "type=container", "--filter", "event=die", "--filter", "event=kill",
                                 "--filter", "event=oom", "--format", "{{json .}}"],
                                capture_output=True, text=True, timeout=60)
        lines = []
        for line in result.stdout.splitlines():
            event = json.loads(line)
            attributes = event.get("Actor", {}).get("Attributes", {})
            lines.append(f"{event.get('time')} {attributes.get('name')} {event.get('Action')} "
                         f"exitCode={attributes.get('exitCode', '-')} signal={attributes.get('signal', '-')}")
        return lines or [result.stderr.strip()[-300:] or "No container deaths."]

    @staticmethod
    def oom_reports(since: float) -> list[list[str]]:
        """The kernel's OOM reports since a time, without call traces: the trigger, the cgroup's memory statistics,
        the task table and the kill line."""
        kernel = subprocess.run(["journalctl", "-k", "--since", f"@{since:.0f}", "--no-pager", "-q", "-o", "cat"],
                                capture_output=True, text=True, timeout=60)
        lines, reports = kernel.stdout.splitlines(), []
        for index, line in enumerate(lines):
            if "invoked oom-killer" not in line:
                continue
            report = []
            for entry in lines[index:index + 200]:
                if not entry[:1].isspace() and "+0x" not in entry:
                    report.append(entry[:300])
                if "Killed process" in entry:
                    break
            reports.append(report)
        return reports or [[kernel.stderr.strip()[-300:] or "No kernel OOM report."]]

    def render_jobs(self, username: str) -> int:
        return int(self.sql("SELECT count(*) FROM render_jobs r JOIN accounts a ON a.id = r.owner_id "
                            "WHERE a.username = :'username';", username=username))

    def render_slots(self, username: str) -> int:
        return int(self.sql("SELECT count(*) FROM account_render_slots s JOIN accounts a ON a.id = s.account_id "
                            "WHERE a.username = :'username';", username=username))


class Diagnosed(AssertionError):
    """A failed check whose structured evidence is kept whole beside its truncated message."""

    def __init__(self, message: str, diagnostics: dict) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


class Evidence:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.checks: list[dict] = []
        self.context: dict = {}

    def run(self, name: str, check, *arguments):
        started = time.monotonic()
        entry = {"name": name, "status": "failed"}
        self.checks.append(entry)
        try:
            details = check(*arguments) or {}
            entry.update(status="passed", details=details)
            print(f"PASS {name}: {json.dumps(details)}", flush=True)
        except BaseException as error:
            entry["error"] = "".join(traceback.format_exception_only(error)).strip()[:8000]
            if isinstance(error, Diagnosed):  # Kept whole: the error text above is truncated.
                entry["diagnostics"] = error.diagnostics
            print(f"FAIL {name}: {entry['error']}", flush=True)
            raise
        finally:
            entry["seconds"] = round(time.monotonic() - started, 1)
            self.write()

    def write(self) -> None:
        if self.path is not None:
            self.path.write_text(json.dumps({**self.context, "checks": self.checks}, indent=2) + "\n", encoding="utf-8")


def terminal_job(account: StagingAccount, job_id: str, timeout: int = 420) -> dict:
    def finished():
        job = account.get(f"/api/renders/{job_id}")
        return job if job["status"] in TERMINAL else None
    job = wait_for(finished, f"Render {job_id} did not finish", timeout)
    if job["status"] == "failed":
        # Keep the end of the render log with the evidence: the stack is gone by the time anyone reads it.
        status, _, body = account.call(f"/api/renders/{job_id}/logs")
        job["logTail"] = json.loads(body).get("logs", "")[-1500:] if status == 200 else f"logs unavailable ({status})"
    return job


# Attempt directories left by a killed attempt, as {directory: bytes}; reported in the evidence as a gap.
LEFTOVERS: dict[str, int] = {}


def verified_single_mp4(account: StagingAccount, host: Host, job: dict) -> dict:
    """The job published exactly one MP4 and it matches the manifest. A killed attempt cannot run its own
    cleanup, so its scratch directory may remain; it must hold no MP4 and is recorded as a gap."""
    manifest = account.get(job["manifestUrl"])
    status, _, movie = account.call(job["artifactUrl"])
    assert status == 200 and manifest["verification"]["decoded"], (status, manifest["verification"])
    assert manifest["verification"]["sha256"] == hashlib.sha256(movie).hexdigest(), "MP4 differs from its manifest"
    files = host.python(host.worker, JOB_FILES, job["id"])
    assert files["mp4"] == [f"/app/data/renders/{job['id']}/output.mp4"], f"Expected one published MP4: {files}"
    LEFTOVERS.update(files["attempts"])
    return {"jobId": job["id"], "attempt": job["attempt"], "sha256": manifest["verification"]["sha256"],
            "bytes": len(movie), "leftoverAttemptBytes": sum(files["attempts"].values())}


SANDBOX_MEMORY = 2 * 1024 ** 3
MEMORY_HEADROOM = .75  # A retried render must peak below 1.5 GiB of the sandbox's 2 GiB.


def retry_memory(host: Host, job: dict) -> dict:
    """Where the published attempt peaked in the sandbox (rendering, encoding, collecting) with headroom left."""
    memory = wait_for(lambda: host.sandbox_memory(job["id"], job["attempt"]),
                      f"The worker logged no sandbox memory profile for attempt {job['attempt']}", 30)
    assert memory["limit_bytes"] == SANDBOX_MEMORY and not memory["oom_kills"], f"Sandbox memory: {memory}"
    assert memory["peak_bytes"] <= MEMORY_HEADROOM * SANDBOX_MEMORY, (
        f"The retry peaked within {1 - MEMORY_HEADROOM:.0%} of the sandbox memory limit: {memory}")
    return memory


def create_project(account: StagingAccount, name: str) -> dict:
    project = account.get("/api/examples")[0]
    project.update(id=str(uuid4()), name=name)
    status, _, body = account.call("/api/projects", project)
    assert status == 201, (status, body[:300])
    return json.loads(body)


def preflight(account: StagingAccount, host: Host) -> dict:
    assert not host.sandboxes(all_states=True), "Remove leftover sandbox containers before the check."
    assert account.get("/api/projects") == [], "Use a fresh disposable account that owns no projects."
    assert host.render_slots(account.username) == 0, "The account already holds a render slot"
    limits = {name: int(host.env(host.api, f"MANIM_STUDIO_{name}", default)) for name, default in (
        ("ACCOUNT_QUEUED_RENDERS", "4"), ("ACCOUNT_ACTIVE_RENDERS", "1"),
        ("ACCOUNT_STORAGE_BYTES", str(2 * 1024 ** 3)), ("MAX_ASSET_BYTES", str(100 * MIB)))}
    assert limits["ACCOUNT_STORAGE_BYTES"] * .6 <= limits["MAX_ASSET_BYTES"], (
        "Configure a storage quota of at most 1.6 times the asset upload limit on the disposable stack.")
    return limits


def verify_queue_quota(account: StagingAccount, host: Host, limit: int) -> dict:
    docker("stop", host.worker)
    jobs = []
    try:
        keys = [uuid4().hex for _ in range(limit + 2)]

        def submit(key: str):
            return account.call("/api/renders", SCENE, key=key)

        with ThreadPoolExecutor(len(keys)) as threads:
            results = list(threads.map(submit, keys))
        jobs = [json.loads(body)["id"] for status, _, body in results if status == 202]
        assert sorted(result[0] for result in results) == [202] * limit + [429, 429], [r[0] for r in results]
        assert all(b"queue already has" in body for status, _, body in results if status == 429), "Not a queue quota refusal"
        admitted = next(index for index, result in enumerate(results) if result[0] == 202)
        verify_replay(account, host, SCENE, keys[admitted], jobs[0], published=False)
        for job_id in jobs:
            assert account.call(f"/api/renders/{job_id}/cancel", {})[0] == 200, "cancel"
        jobs = []
        # Cancelled renders no longer count against the queue.
        again = submit(uuid4().hex)
        assert again[0] == 202, f"Cancelling did not free the queue: {again[0]} {again[2][:200]}"
        jobs = [json.loads(again[2])["id"]]
    finally:
        try:
            for job_id in jobs:
                assert account.call(f"/api/renders/{job_id}/cancel", {})[0] == 200
        finally:
            docker("start", host.worker)
    return {"accepted": limit, "rejected": 2, "replayReturnedOriginal": True, "acceptedAfterCancel": True}


def verify_storage_quota(account: StagingAccount, host: Host, project: dict, limit: int) -> dict:
    """Concurrent uploads cannot overcommit, an interrupted upload holds nothing, and deletes return space."""
    size = int(limit * .6)
    with ThreadPoolExecutor(2) as threads:
        results = list(threads.map(lambda name: account.upload(project["id"], name, size), ["first.bin", "second.bin"]))
    statuses = sorted(status for status, _, _ in results)
    assert statuses == [201, 429], statuses
    assert b"storage is full" in next(body for status, _, body in results if status == 429), "Not a storage refusal"
    kept = json.loads(next(body for status, _, body in results if status == 201))

    sent = account.interrupted_upload(project["id"], int(limit * .3))
    time.sleep(3)
    assets = account.get(f"/api/projects/{project['id']}/assets")
    assert [asset["id"] for asset in assets] == [kept["id"]], assets
    assert host.python(host.api, TEMPORARY_UPLOADS) == [], "An interrupted upload left a temporary file"
    assert host.python(host.worker, PROJECT_FILES, project["id"]) == [kept["id"]], "Artifact store holds an orphan"

    assert account.call(f"/api/projects/{project['id']}/assets/{kept['id']}", method="DELETE")[0] == 204, "delete kept"
    large = account.upload(project["id"], "reclaimed.bin", int(limit * .9))
    assert large[0] == 201, (large[0], large[2][:200])
    reclaimed = json.loads(large[2])
    assert account.call(f"/api/projects/{project['id']}/assets/{reclaimed['id']}", method="DELETE")[0] == 204, "delete"
    remaining = host.python(host.worker, PROJECT_FILES, project["id"])
    assert remaining == [], f"Deleted assets still hold bytes: {remaining}"
    return {"limitBytes": limit, "concurrentUploadBytes": size, "concurrentStatuses": statuses,
            "interruptedAfterBytes": sent, "reclaimedUploadBytes": int(limit * .9)}


def verify_publication_quota(account: StagingAccount, host: Host, project: dict, limit: int) -> dict:
    """A render that would exceed storage publishes nothing; freeing space lets the retry publish one MP4."""
    filler = account.upload(project["id"], "filler.bin", limit - 1024)
    assert filler[0] == 201, (filler[0], filler[2][:200])
    filler_id = json.loads(filler[2])["id"]
    status, _, body = account.call("/api/renders", SCENE, key=uuid4().hex)
    if status == 429:
        # A release may refuse up front when storage is already full instead of failing at publication.
        assert b"storage is full" in body, (status, body[:300])
        refused = {"id": None, "message": json.loads(body)["detail"], "stage": "submission"}
    else:
        assert status == 202, (status, body[:300])
        refused = terminal_job(account, json.loads(body)["id"])
        assert refused["status"] == "failed" and "storage is full" in (refused["message"] or ""), refused
        leftover = host.python(host.worker, JOB_FILES, refused["id"])["mp4"]
        assert refused["artifactUrl"] is None and leftover == [], f"Refused render left {leftover}"
        refused["stage"] = "publication"
    assert host.render_slots(account.username) == 0, "Refused render kept its slot"
    assert account.call(f"/api/projects/{project['id']}/assets/{filler_id}", method="DELETE")[0] == 204, "delete filler"
    status, _, body = account.call("/api/renders", SCENE, key=uuid4().hex)
    assert status == 202, (status, body[:300])
    retried = terminal_job(account, json.loads(body)["id"])
    assert retried["status"] == "succeeded", retried
    return {"refusedJob": refused["id"], "refusedAt": refused["stage"], "refusal": refused["message"],
            "retry": verified_single_mp4(account, host, retried)}


def verify_replay(account: StagingAccount, host: Host, scene: dict, key: str, job_id: str, published: bool) -> dict:
    """Replaying an Idempotency-Key returns the original job, adds no job and, once published, keeps one MP4."""
    jobs_before = host.render_jobs(account.username)
    status, _, body = account.call("/api/renders", scene, key=key)
    if status != 202:
        raise AssertionError(f"Replay was refused with {status}: {body[:300]!r}")
    replayed = json.loads(body)["id"]
    if replayed != job_id:
        raise AssertionError(f"Replay returned job {replayed} instead of the original {job_id}")
    jobs_after = host.render_jobs(account.username)
    assert jobs_after == jobs_before, f"Replay added render jobs ({jobs_before} before, {jobs_after} after)"
    if published:
        files = host.python(host.worker, JOB_FILES, job_id)["mp4"]
        assert files == [f"/app/data/renders/{job_id}/output.mp4"], f"Expected exactly one MP4 after the replay: {files}"
    return {"replayStatus": status, "replayedJob": replayed, "accountJobs": jobs_after}


def verify_render_deletion(account: StagingAccount, host: Host, job_id: str) -> dict:
    """Deleting an MP4 removes its files and returns its bytes to the account's quota."""
    before = account.get("/api/account/storage")
    stored = next(item for item in before["renders"] if item["id"] == job_id)
    status, _, body = account.call(f"/api/renders/{job_id}", method="DELETE")
    assert status == 204, (status, body[:200])
    after = account.get("/api/account/storage")
    assert all(item["id"] != job_id for item in after["renders"]), "The deleted MP4 is still listed"
    assert before["usedBytes"] - after["usedBytes"] == stored["sizeBytes"], (before["usedBytes"], after["usedBytes"])
    assert host.python(host.worker, JOB_FILES, job_id)["mp4"] == [], "The deleted MP4 is still in the data volume"
    assert account.call(f"/api/renders/{job_id}/artifacts")[0] == 404
    return {"deletedJob": job_id, "reclaimedBytes": stored["sizeBytes"], "usedBytesAfter": after["usedBytes"]}


def start_long_render(account: StagingAccount, host: Host) -> tuple[dict, str, str]:
    key = uuid4().hex
    status, _, body = account.call("/api/renders", LONG_SCENE, key=key)
    assert status == 202, (status, body[:300])
    job = json.loads(body)
    sandbox = wait_for(lambda: host.sandboxes(), "No hosted sandbox started", 120)
    assert len(sandbox) == 1, f"Expected one sandbox, found {sandbox}"
    return job, key, sandbox[0]


def inspect_sandbox(container: str, allow_swap_gap: bool) -> dict:
    info, = json.loads(docker("inspect", container))
    host = info["HostConfig"]
    observed = {"user": info["Config"]["User"], "readOnlyRoot": host["ReadonlyRootfs"], "network": host["NetworkMode"],
                "capDrop": host["CapDrop"], "privileged": host["Privileged"], "binds": host["Binds"],
                "tmpfs": sorted(host["Tmpfs"] or {}), "pids": host["PidsLimit"], "memory": host["Memory"],
                "memorySwap": host["MemorySwap"], "nanoCpus": host["NanoCpus"],
                "noNewPrivileges": "no-new-privileges" in (host["SecurityOpt"] or [])}
    expected = {"user": "10001:10001", "readOnlyRoot": True, "network": "none", "capDrop": ["ALL"], "privileged": False,
                "binds": None, "tmpfs": ["/tmp", "/work"], "pids": 96, "memory": 2 * 1024 ** 3,
                "memorySwap": 2 * 1024 ** 3, "nanoCpus": 2_000_000_000, "noNewPrivileges": True}
    if allow_swap_gap and observed["memorySwap"] == -1:
        # Docker drops --memory-swap on hosts without swap accounting (docker info: "No swap limit support").
        expected["memorySwap"] = -1
        observed["swapGap"] = "memory-swap limit dropped by a host without swap accounting"
    differences = {key: (observed[key], value) for key, value in expected.items() if observed[key] != value}
    assert not differences, f"Sandbox settings differ (observed, expected): {differences}"
    return observed


def preview(account: StagingAccount) -> tuple[int, str]:
    request = {key: SCENE[key] for key in ("graph", "timeline", "scene")}
    status, _, body = account.call("/api/graphs/preview-frame", {**request, "time": 0.2}, timeout=240)
    return status, body[:300].decode(errors="replace") if status != 200 else ""


def verify_pool_interruption(account: StagingAccount, host: Host, allow_swap_gap: bool) -> dict:
    """The active-render slot is held during a render; a killed Celery pool process retries the same job once."""
    job, key, sandbox = start_long_render(account, host)
    isolation = inspect_sandbox(sandbox, allow_swap_gap)
    busy, detail = preview(account)
    assert busy == 429 and "render slots are busy" in detail, f"A preview ran while the render slot was busy: {busy} {detail}"
    interrupted_at = time.monotonic()
    interrupted = docker("exec", host.worker, "python", "-c", INTERRUPT_WORKER, timeout=120)
    assert interrupted.splitlines() == ["armed", job["id"]], f"Interruption probe: {interrupted}"
    recovered = terminal_job(account, job["id"])
    recovery_seconds = round(time.monotonic() - interrupted_at, 1)
    assert recovered["status"] == "succeeded" and recovered["attempt"] == 2, recovered
    published = verified_single_mp4(account, host, recovered)
    memory = retry_memory(host, recovered)
    replay = verify_replay(account, host, LONG_SCENE, key, job["id"], published=True)
    wait_for(lambda: not host.sandboxes(all_states=True), "Sandbox containers were not removed", 30)
    assert host.render_slots(account.username) == 0, "The interrupted render kept its slot"
    reclaimed, detail = preview(account)
    assert reclaimed == 200, f"Preview did not reclaim the render slot: {reclaimed} {detail}"
    return {"isolation": isolation, "previewWhileBusy": busy, "previewAfter": reclaimed,
            "recoverySeconds": recovery_seconds, "replay": replay, "memory": memory, **published}


def verify_worker_restart(account: StagingAccount, host: Host) -> dict:
    """A hard-killed worker container loses its sandbox; the restarted worker publishes attempt two once."""
    since = time.time() - 1
    job, key, sandbox = start_long_render(account, host)
    wait_for(lambda: account.get(f"/api/renders/{job['id']}")["status"] == "running", "Render did not start", 60)
    killed_at = time.monotonic()
    docker("kill", "--signal", "KILL", host.worker)
    wait_for(lambda: sandbox not in host.sandboxes(all_states=True), "The broker kept the orphaned sandbox", 60)
    orphan_removed = round(time.monotonic() - killed_at, 1)
    docker("start", host.worker)
    recovered = terminal_job(account, job["id"], timeout=600)
    recovery_seconds = round(time.monotonic() - killed_at, 1)
    if recovered["status"] != "succeeded" or recovered["attempt"] != 2:
        diagnostics = {"job": {key: recovered.get(key) for key in ("status", "attempt", "message")},
                       "logTail": (recovered.get("logTail") or "")[-1500:],
                       "containerEvents": host.events(since), "kernelOomReports": host.oom_reports(since),
                       "memoryPeaks": host.python(host.worker, MEMORY_PEAKS),
                       "memoryByPhase": host.sandbox_memory(job["id"], recovered["attempt"])}
        broker = subprocess.run(["journalctl", "-u", f"manim-studio-broker-{host.project}", "-n", "40", "--no-pager"],
                                capture_output=True, text=True, timeout=60)
        socket_dir = subprocess.run(["docker", "exec", host.worker, "ls", "-ln", "/run/manim-studio"],
                                    capture_output=True, text=True, timeout=60)
        raise Diagnosed(json.dumps({"job": recovered, "files": host.python(host.worker, JOB_FILES, job["id"]),
                                    "workerLog": host.mentions(host.worker, job["id"]),
                                    "apiLog": host.mentions(host.api, job["id"]),
                                    "brokerJournal": (broker.stdout or broker.stderr).splitlines()[-40:],
                                    "socketDirectory": (socket_dir.stdout or socket_dir.stderr).splitlines(),
                                    "sandboxes": host.sandboxes(all_states=True)}, indent=1), diagnostics)
    published = verified_single_mp4(account, host, recovered)
    memory = retry_memory(host, recovered)
    replay = verify_replay(account, host, LONG_SCENE, key, job["id"], published=True)
    wait_for(lambda: not host.sandboxes(all_states=True), "Sandbox containers were not removed", 30)
    assert host.render_slots(account.username) == 0, "The restarted render kept its slot"
    return {"orphanSandboxRemovedSeconds": orphan_removed, "recoverySeconds": recovery_seconds, "replay": replay,
            "memory": memory, **published}


def verify_clean_state(account: StagingAccount, host: Host, project: dict) -> dict:
    """Every succeeded job has one MP4, failed and cancelled jobs have none, and nothing is left running."""
    assert not host.sandboxes(all_states=True), "Sandbox containers remain"
    assert host.render_slots(account.username) == 0, "Render slots remain"
    jobs = account.get(f"/api/projects/{project['id']}/renders")
    ids = [row for row in host.sql(
        "SELECT r.id, r.status FROM render_jobs r JOIN accounts a ON a.id = r.owner_id "
        "WHERE a.username = :'username' ORDER BY r.created_at;", username=account.username).splitlines()]
    counts = {"succeeded": 0, "failed": 0, "cancelled": 0}
    for row in ids:
        job_id, status = row.split("|")
        files = host.python(host.worker, JOB_FILES, job_id)
        LEFTOVERS.update(files["attempts"])
        expected = [f"/app/data/renders/{job_id}/output.mp4"] if status == "succeeded" else []
        assert files["mp4"] == expected, (job_id, status, files)
        counts[status] = counts.get(status, 0) + 1
    assert all(job["status"] in TERMINAL for job in jobs), "A project render is still active"
    return {"jobs": counts, "leftoverAttemptDirectories": len(LEFTOVERS), "leftoverAttemptBytes": sum(LEFTOVERS.values())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("origin")
    parser.add_argument("compose_project")
    parser.add_argument("--accounts", type=Path, required=True, help="operator accounts file (JSON, mode 0600)")
    parser.add_argument("--account", default="quota", help="key of a fresh disposable account in the accounts file")
    parser.add_argument("--ca-file", help="trust this certificate for the loopback stack")
    parser.add_argument("--local-self-signed-cert", action="store_true", help="skip TLS verification (isolated loopback only)")
    parser.add_argument("--evidence", type=Path, help="write per-check results as JSON")
    parser.add_argument("--staging-host", action="store_true",
                        help="allow the deployment's real HTTPS origin when run on its own Docker host (staging only: "
                             "the checks stop and kill the render worker)")
    parser.add_argument("--allow-swap-gap", action="store_true",
                        help="accept a sandbox whose memory-swap limit the host dropped (disposable hosts only)")
    args = parser.parse_args()
    parsed = urlsplit(args.origin)
    if parsed.scheme != "https" or (parsed.hostname not in {"localhost", "127.0.0.1"} and not args.staging_host):
        parser.error("Use a disposable HTTPS stack on loopback, or --staging-host on the staging deployment's own host.")
    if docker("info", "--format", "{{.OSType}}") != "linux":
        parser.error("Run on the Linux Docker host of the disposable stack.")
    context = ssl.create_default_context(cafile=args.ca_file)
    if args.local_self_signed_cert:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    credentials = json.loads(args.accounts.read_text(encoding="utf-8"))["accounts"][args.account]
    host = Host(args.compose_project)
    account = StagingAccount(args.origin, credentials["username"], credentials["password"], context)
    evidence = Evidence(args.evidence)
    evidence.context = {"origin": args.origin, "composeProject": args.compose_project, "account": args.account,
                        "apiImage": docker("inspect", "--format", "{{.Image}}", host.api),
                        "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        limits = {}
        evidence.run("preflight", lambda: limits.update(preflight(account, host)) or limits)
        project = create_project(account, f"Recovery check {uuid4().hex[:8]}")
        evidence.run("queued_render_quota", verify_queue_quota, account, host, limits["ACCOUNT_QUEUED_RENDERS"])
        evidence.run("storage_quota_and_interrupted_upload", verify_storage_quota, account, host, project,
                     limits["ACCOUNT_STORAGE_BYTES"])
        published = {}
        evidence.run("storage_quota_blocks_publication", lambda: published.update(verify_publication_quota(
            account, host, project, limits["ACCOUNT_STORAGE_BYTES"])) or published)
        evidence.run("render_deletion_reclaims_storage", verify_render_deletion, account, host,
                     published["retry"]["jobId"])
        evidence.run("pool_interruption_retry", verify_pool_interruption, account, host, args.allow_swap_gap)
        evidence.run("worker_restart_retry", verify_worker_restart, account, host)
        evidence.run("clean_final_state", verify_clean_state, account, host, project)
    except BaseException:
        sys.exit(1)
    finally:
        evidence.context["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        evidence.context["rateLimitWaits"] = RATE_LIMIT_WAITS
        if LEFTOVERS:
            evidence.context["gaps"] = [f"Killed attempts left {len(LEFTOVERS)} scratch directories "
                                        f"({sum(LEFTOVERS.values())} bytes) in the data volume: {sorted(LEFTOVERS)}"]
        evidence.write()


if __name__ == "__main__":
    main()
