"""Check quotas and worker recovery on a disposable, loopback-only Linux hosted stack."""
from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from verify_compose_rendering import INTERRUPT_WORKER, SCENE, wait_for


def docker(*arguments: str) -> str:
    return subprocess.check_output(["docker", *arguments], text=True, timeout=40).strip()


class StagingAccount:
    def __init__(self, origin: str, password: str, context: ssl.SSLContext) -> None:
        self.origin = origin
        self.context = context
        self.headers = {"Origin": origin, "Content-Type": "application/json"}
        status, headers, response = self.call("/api/session/login", {"username": "alice", "password": password})
        assert status == 200, "Could not sign in to the provisioned staging account."
        self.headers["Cookie"] = headers["Set-Cookie"].split(";", 1)[0]
        self.headers["X-CSRF-Token"] = json.loads(response)["csrfToken"]

    def call(self, path: str, data: dict | None = None, *, key: str | None = None):
        headers = dict(self.headers)
        if key is not None:
            headers["Idempotency-Key"] = key
        request = Request(self.origin + path, encoded(data), headers)
        try:
            with urlopen(request, context=self.context, timeout=30) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    def get(self, path: str) -> dict:
        status, _, body = self.call(path)
        assert status == 200, (path, status)
        return json.loads(body)


def encoded(value: dict | None) -> bytes | None:
    return json.dumps(value).encode() if value is not None else None


def verify_quota(account: StagingAccount, worker: str, limit: int) -> None:
    docker("stop", worker)
    jobs = []
    try:
        keys = [uuid4().hex for _ in range(limit + 2)]

        def submit(key: str):
            return account.call("/api/renders", SCENE, key=key)

        with ThreadPoolExecutor(len(keys)) as threads:
            results = list(threads.map(submit, keys))
        jobs = [json.loads(body)["id"] for status, _, body in results if status == 202]
        assert sorted(result[0] for result in results) == [202] * limit + [429, 429]
        admitted = next(index for index, result in enumerate(results) if result[0] == 202)
        replay = submit(keys[admitted])
        assert replay[0] == 202 and json.loads(replay[2])["id"] == jobs[0]
        print(f"Concurrent PostgreSQL quota accepted {limit} jobs and rejected two. Replay returned the original job.", flush=True)
    finally:
        try:
            for job_id in jobs:
                assert account.call(f"/api/renders/{job_id}/cancel", {})[0] == 200
        finally:
            docker("start", worker)


def verify_recovery(account: StagingAccount, worker: str) -> None:
    scene = deepcopy(SCENE)
    scene["scene"] = {"pixelWidth": 1920, "pixelHeight": 1080, "frameRate": 30, "quality": "production"}
    scene["timeline"][0]["duration"] = 8
    status, _, body = account.call("/api/renders", scene, key=uuid4().hex)
    assert status == 202, (status, body)
    job = json.loads(body)
    running = wait_for(lambda: docker("ps", "-q", "--filter", "name=manim-job-"), "No hosted sandbox started", 60)
    container, = running.splitlines()
    info, = json.loads(docker("inspect", container))
    host = info["HostConfig"]
    assert info["Config"]["User"] == "10001:10001" and host["ReadonlyRootfs"]
    assert host["NetworkMode"] == "none" and host["CapDrop"] == ["ALL"] and not host["Privileged"]
    assert not host["Binds"] and set(host["Tmpfs"]) == {"/tmp", "/work"}
    assert host["PidsLimit"] == 96 and host["Memory"] == 2 * 1024 ** 3 and host["NanoCpus"] == 2_000_000_000
    assert "no-new-privileges" in host["SecurityOpt"]
    interrupted = docker("exec", worker, "python", "-c", INTERRUPT_WORKER)
    assert interrupted.splitlines() == ["armed", job["id"]], interrupted

    def terminal():
        result = account.get(f"/api/renders/{job['id']}")
        return result if result["status"] in {"succeeded", "failed", "cancelled"} else None

    recovered = wait_for(terminal, "Hosted render did not recover", 360)
    assert recovered["status"] == "succeeded" and recovered["attempt"] == 2, recovered
    manifest = account.get(recovered["manifestUrl"])
    status, _, movie = account.call(recovered["artifactUrl"])
    assert status == 200 and manifest["verification"]["sha256"] == hashlib.sha256(movie).hexdigest()
    assert not docker("ps", "-aq", "--filter", "name=manim-job-")
    print("Inspected job isolation, interrupted its Celery pool process, and verified attempt two and sandbox cleanup.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("compose_project")
    parser.add_argument("--queued-limit", type=int, default=4)
    parser.add_argument("--local-self-signed-cert", action="store_true")
    args = parser.parse_args()
    parsed = urlsplit(args.origin)
    if parsed.scheme != "https" or parsed.hostname not in {"localhost", "127.0.0.1"}:
        parser.error("Use a disposable HTTPS development stack on loopback.")
    if not 1 <= args.queued_limit <= 10:
        parser.error("Use a queue limit between one and ten in staging.")
    worker = f"{args.compose_project}-render-worker-1"
    assert docker("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}', worker) == args.compose_project
    assert not docker("ps", "-aq", "--filter", "name=manim-job-")
    context = ssl.create_default_context()
    if args.local_self_signed_cert:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    account = StagingAccount(args.origin, sys.stdin.readline().strip(), context)
    verify_quota(account, worker, args.queued_limit)
    verify_recovery(account, worker)


if __name__ == "__main__":
    main()
