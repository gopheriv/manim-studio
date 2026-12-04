"""Operational checks on a disposable hosted stack started by hosted_stack.py. Run on its Docker host as root:

    python3 services/api/scripts/verify_host_operations.py --state /srv/m2m/relcheck --evidence operations.json

- wall_clock_limit: a render that outlives its deadline is stopped by the sandbox and its container removed.
- certificate_renewal: a renewed certificate is served after `nginx -s reload`, with no failed requests during it.
- restart_recovery: after the Docker daemon restarts and the broker is killed (it must come back under systemd),
  every service returns and a render publishes one MP4 that matches its manifest. This stands in for a host reboot,
  which still has to be tried on the real host.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from hosted_stack import Stack, make_tls, systemd_available, wait_for_health  # noqa: E402
from sandbox_transport import request_render  # noqa: E402
from verify_compose_rendering import SCENE, wait_for  # noqa: E402
from verify_hosted_recovery import StagingAccount  # noqa: E402

SLEEPING_SCENE = "import time\ntime.sleep(300)\n"
SERVICES = ("db", "redis", "qdrant", "api", "render-worker", "web")


def docker(*arguments: str, timeout: int = 60) -> str:
    return subprocess.check_output(["docker", *arguments], text=True, timeout=timeout).strip()


def sandboxes() -> list[str]:
    return docker("ps", "-aq", "--filter", "name=manim-job-").split()


def wall_clock_limit(stack: Stack) -> dict:
    """The broker's sandbox stops a render at its deadline: exit status 124 and no container left."""
    with tempfile.TemporaryDirectory() as scratch:
        source, media = Path(scratch) / "scene.py", Path(scratch) / "media"
        source.write_text(SLEEPING_SCENE, encoding="utf-8")
        media.mkdir()
        started = time.monotonic()
        status = request_render(str(stack.state / "sandbox" / "sandbox.sock"), source, media, "preview", 5)
        elapsed = round(time.monotonic() - started, 1)
    assert status == 124, f"Expected the sandbox's timeout status 124, got {status}"
    assert elapsed < 30, f"The 5 s render took {elapsed} s to stop"
    wait_for(lambda: not sandboxes(), "The timed-out sandbox container remained", 20)
    return {"deadlineSeconds": 5, "exitStatus": status, "stoppedAfterSeconds": elapsed}


def served_fingerprint(origin: str) -> str:
    target = urlsplit(origin)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((target.hostname, target.port), timeout=10) as raw:
        with context.wrap_socket(raw, server_hostname=target.hostname) as connection:
            return hashlib.sha256(connection.getpeercert(binary_form=True)).hexdigest()


def certificate_renewal(stack: Stack) -> dict:
    """Replace the certificate files, reload nginx, and keep requests flowing the whole time."""
    before = served_fingerprint(stack.origin)
    stop, results = threading.Event(), {"ok": 0, "failed": 0}
    unverified = ssl.create_default_context()
    unverified.check_hostname = False
    unverified.verify_mode = ssl.CERT_NONE

    def traffic() -> None:
        while not stop.is_set():
            try:
                with urlopen(f"{stack.origin}/api/health", context=unverified, timeout=10) as response:
                    results["ok" if response.status == 200 else "failed"] += 1
            except OSError:
                results["failed"] += 1
            time.sleep(0.05)

    worker = threading.Thread(target=traffic)
    worker.start()
    try:
        time.sleep(1)
        make_tls(stack, stack.meta["apiImageId"])  # A renewal writes new files in place, as certbot would.
        docker("exec", f"{stack.project}-web-1", "nginx", "-s", "reload")
        after = wait_for(lambda: (fingerprint := served_fingerprint(stack.origin)) != before and fingerprint,
                         "nginx kept serving the old certificate", 30)
        time.sleep(1)
    finally:
        stop.set()
        worker.join()
    assert results["failed"] == 0, f"{results['failed']} requests failed during the reload"
    with urlopen(f"{stack.origin}/api/health", context=stack.ssl_context(), timeout=10) as response:
        assert response.status == 200  # The new certificate verifies against the renewed file.
    return {"before": before[:16], "after": after[:16], "requestsDuringReload": results["ok"], "failed": 0}


def restart_recovery(stack: Stack, account_key: str) -> dict:
    """Restart the Docker daemon and kill the broker, then render once and verify the MP4."""
    if not systemd_available():
        raise RuntimeError("Needs systemd to restart Docker and supervise the broker; run it on the CI runner or host.")
    started = time.monotonic()
    subprocess.run(["systemctl", "restart", "docker"], check=True, timeout=300)
    unit = stack.meta.get("broker", {}).get("unit")
    assert unit, "The broker is not running under systemd"
    subprocess.run(["systemctl", "kill", "--signal=KILL", unit], check=True, timeout=60)
    wait_for(lambda: subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0
             and (stack.state / "sandbox" / "sandbox.sock").exists(), "The broker did not come back", 60)

    def running() -> list[str]:
        states = {}
        for service in SERVICES:
            name = f"{stack.project}-{service}-1"
            states[service] = subprocess.run(["docker", "inspect", "--format", "{{.State.Status}}", name],
                                             capture_output=True, text=True).stdout.strip()
        return [service for service, state in states.items() if state != "running"]

    try:
        wait_for(lambda: not running(), "Services did not return after the Docker restart", 180)
    except TimeoutError as error:
        raise AssertionError(f"Not running after the Docker restart: {running()}") from error
    wait_for_health(stack, timeout=180)
    recovered = round(time.monotonic() - started, 1)
    credentials = json.loads((stack.state / "accounts.json").read_text())["accounts"][account_key]
    account = StagingAccount(stack.origin, credentials["username"], credentials["password"], stack.ssl_context())
    status, _, body = account.call("/api/renders", SCENE, key=uuid4().hex)
    assert status == 202, (status, body[:300])
    job_id = json.loads(body)["id"]
    job = wait_for(lambda: (current := account.get(f"/api/renders/{job_id}"))["status"] in {"succeeded", "failed"}
                   and current, "The render after the restart did not finish", 420)
    assert job["status"] == "succeeded", job
    manifest = account.get(job["manifestUrl"])
    status, _, movie = account.call(job["artifactUrl"])
    assert status == 200 and manifest["verification"]["sha256"] == hashlib.sha256(movie).hexdigest()
    wait_for(lambda: not sandboxes(), "A sandbox container remained after the render", 30)
    return {"secondsUntilHealthy": recovered, "renderAfterRestart": job_id, "sha256": manifest["verification"]["sha256"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--account", default="b", help="an account in the stack's accounts file for the render")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    stack = Stack(args.state)
    results: dict = {"origin": stack.origin, "composeProject": stack.project, "checks": {}}
    failed = False
    for name, check in (("wall_clock_limit", lambda: wall_clock_limit(stack)),
                        ("certificate_renewal", lambda: certificate_renewal(stack)),
                        ("restart_recovery", lambda: restart_recovery(stack, args.account))):
        try:
            details = check()
            results["checks"][name] = {"status": "passed", **details}
            print(f"PASS {name}: {json.dumps(details)}", flush=True)
        except BaseException as error:
            failed = True
            message = "".join(traceback.format_exception_only(error)).strip()[:1500]
            results["checks"][name] = {"status": "failed", "error": message}
            print(f"FAIL {name}: {message}", flush=True)
        if args.evidence:
            args.evidence.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
