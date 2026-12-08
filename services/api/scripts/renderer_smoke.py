"""Smoke-test the private renderer on a disposable Linux host (run as root; used by renderer-smoke.yml).

Builds the API image, starts the sandbox broker and the renderer stack exactly as docs/private-renderer.md describes
(docker-compose.renderer.yml, bound to loopback here instead of a Tailscale address), then runs a remote-mode editor
API from the same image and drives it like the Render button: a synthetic 480p draft and a 1080p final render, a
cancellation, and an editor restart in the middle of a render. Every MP4 must match its manifest. Evidence (JSON, MP4s,
manifests) goes to --evidence. Nothing here uses credentials beyond a random token created for this run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

REPO = Path(__file__).resolve().parents[3]
PROJECT = "m2m-renderer-smoke"
IMAGE = "manim-studio-render:renderer-smoke"
RENDERER = "http://127.0.0.1:8000"
EDITOR_PORT = 8101
EDITOR = f"http://127.0.0.1:{EDITOR_PORT}"
SANDBOX_GID = 10001


def scene(duration: float, quality: str) -> dict:
    return {
        "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"},
                            {"id": "draw", "componentId": "animation.create"},
                            {"id": "hold", "componentId": "animation.wait"}],
                  "edges": [{"id": "target", "source": "circle", "target": "draw"}]},
        "timeline": [{"id": "reveal", "nodeId": "draw", "start": 0, "duration": 1},
                     {"id": "rest", "nodeId": "hold", "start": 1, "duration": duration}],
        "scene": {"quality": quality}, "sceneId": "renderer-smoke", "sceneName": "Renderer smoke",
        "revision": f"smoke-{quality}-{duration}",
    }


def run(*command: str, timeout: int = 600, check: bool = True, **kwargs) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, **kwargs)
    if check and result.returncode:
        raise RuntimeError(f"{command[:4]} failed ({result.returncode}): {result.stderr[-2000:]}")
    return result.stdout.strip()


def call(base: str, method: str, path: str, body=None, headers=None, timeout: float = 30):
    request = Request(base + path, data=None if body is None else json.dumps(body).encode(), method=method,
                      headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def wait_until(check, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = check()
        except OSError:
            value = None
        if value:
            return value
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {what}.")


class Smoke:
    def __init__(self, state: Path, evidence: Path) -> None:
        self.state, self.evidence = state, evidence
        self.token = secrets.token_hex(32)
        self.compose_files = ["-f", str(REPO / "docker-compose.yml"), "-f", str(REPO / "docker-compose.renderer.yml"),
                              "-f", str(state / "image.override.yml")]
        self.report: dict = {"checks": {}}

    def compose(self, *arguments: str, timeout: int = 900) -> str:
        return run("docker", "compose", "-p", PROJECT, "--project-directory", str(REPO), *self.compose_files,
                   "--env-file", str(self.state / "renderer.env"), *arguments, timeout=timeout)

    def up(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        self.evidence.mkdir(parents=True, exist_ok=True)
        run("docker", "build", "-q", "-f", "Dockerfile.api", "-t", IMAGE, ".", cwd=REPO, timeout=3600)
        image_id = run("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE)
        sandbox = self.state / "sandbox"
        sandbox.mkdir(exist_ok=True)
        os.chown(sandbox, 0, SANDBOX_GID)
        os.chmod(sandbox, 0o750)
        log = open(self.state / "broker.log", "ab")  # noqa: SIM115 - owned by the broker process.
        self.broker = subprocess.Popen([sys.executable, str(REPO / "services/api/app/sandbox_transport.py"), "serve",
                                        str(sandbox / "sandbox.sock"), image_id], stdout=log, stderr=log,
                                       start_new_session=True)
        wait_until(lambda: (sandbox / "sandbox.sock").exists(), 30, "the sandbox broker socket")
        services = {name: {"image": IMAGE, "pull_policy": "never"} for name in ("migrate", "api", "render-worker")}
        (self.state / "image.override.yml").write_text(json.dumps({"services": services}), encoding="utf-8")
        environment = {
            "MANIM_STUDIO_RENDERER_BIND": "127.0.0.1", "MANIM_STUDIO_RENDERER_TOKEN": self.token,
            "POSTGRES_PASSWORD": secrets.token_hex(16), "MANIM_STUDIO_DB_APP_PASSWORD": secrets.token_hex(16),
            "MANIM_STUDIO_SANDBOX_DIR": str(sandbox),
            "MANIM_STUDIO_RELEASE": run("git", "rev-parse", "--short", "HEAD", cwd=REPO),
        }
        env_file = self.state / "renderer.env"
        env_file.write_text("".join(f"{key}={value}\n" for key, value in environment.items()), encoding="utf-8")
        env_file.chmod(0o600)
        self.compose("up", "-d", "--no-build", "--wait", "db", "redis", "migrate", "api", "render-worker")
        token_file = self.state / "renderer.token"
        token_file.write_text(self.token, encoding="utf-8")
        os.chown(token_file, 0, SANDBOX_GID)
        token_file.chmod(0o640)
        editor_data = self.state / "editor"
        editor_data.mkdir(exist_ok=True)
        os.chown(editor_data, SANDBOX_GID, SANDBOX_GID)
        self.editor_command = [
            "docker", "run", "-d", "--name", "renderer-smoke-editor", "--network", "host", "--user", "10001:10001",
            "-v", f"{editor_data}:/data", "-v", f"{token_file}:/run/renderer.token:ro",
            "-e", "MANIM_STUDIO_DATA_DIR=/data", "-e", "MANIM_STUDIO_RENDER_QUEUE=remote",
            "-e", f"MANIM_STUDIO_RENDERER_URL={RENDERER}", "-e", "MANIM_STUDIO_RENDERER_TOKEN_FILE=/run/renderer.token",
            "-e", "MANIM_STUDIO_RENDERER_NAME=ci-renderer", "-e", "MANIM_STUDIO_LLM_PROVIDER=disabled",
            "-e", "MANIM_STUDIO_VISION_PROVIDER=disabled", "-e", "MANIM_STUDIO_EMBEDDING_PROVIDER=none",
            "-e", "MANIM_STUDIO_QDRANT_URL=", IMAGE,
            "python", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(EDITOR_PORT)]
        run(*self.editor_command)
        self.wait_for_editor()

    def wait_for_editor(self) -> None:
        wait_until(lambda: call(EDITOR, "GET", "/api/health")[0] == 200, 120, "the editor API")
        status = json.loads(call(EDITOR, "GET", "/api/renderer")[1])
        self.report["renderer"] = status
        if not status.get("available") or status.get("sandbox") != "container":
            raise RuntimeError(f"The editor does not see a sandboxed, compatible renderer: {status}")

    def render(self, body: dict) -> str:
        status, raw = call(EDITOR, "POST", "/api/renders", body, {"Idempotency-Key": str(uuid4())})
        if status != 202:
            raise RuntimeError(f"Render was refused ({status}): {raw[:500]!r}")
        return json.loads(raw)["id"]

    def follow(self, job_id: str, timeout: float = 900) -> tuple[dict, list]:
        seen: list = []

        def finished():
            job = json.loads(call(EDITOR, "GET", f"/api/renders/{job_id}")[1])
            key = [job["status"], job["stage"], job.get("message")]
            if not seen or seen[-1] != key:
                seen.append(key)
            return job if job["status"] not in {"queued", "running"} else None

        return wait_until(finished, timeout, f"render {job_id}"), seen

    def collect(self, name: str, job_id: str, size: tuple[int, int]) -> dict:
        status, video = call(EDITOR, "GET", f"/api/renders/{job_id}/artifacts", timeout=120)
        manifest = json.loads(call(EDITOR, "GET", f"/api/renders/{job_id}/manifest")[1])
        verification = manifest["verification"]
        result = {"status": status, "bytes": len(video), "sha256": hashlib.sha256(video).hexdigest(),
                  "manifestSha256": verification["sha256"], "size": [verification["width"], verification["height"]],
                  "frameRate": verification["frameRate"], "duration": verification["duration"],
                  "renderer": manifest.get("renderer"), "visual": (manifest.get("visualReport") or {}).get("status")}
        (self.evidence / f"{name}.mp4").write_bytes(video)
        (self.evidence / f"{name}.manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        result["ok"] = (status == 200 and result["sha256"] == verification["sha256"]
                        and len(video) == verification["sizeBytes"] and tuple(result["size"]) == size)
        return result

    def renderer_has(self, remote_id: str) -> bool:
        status, _ = call(RENDERER, "GET", f"/api/renders/{remote_id}", headers={"Authorization": f"Bearer {self.token}"})
        return status == 200

    def remote_id(self, job_id: str) -> str | None:
        logs = json.loads(call(EDITOR, "GET", f"/api/renders/{job_id}/logs")[1])["logs"]
        for line in logs.splitlines():
            if line.startswith("Sent to renderer") and " as job " in line:
                return line.rsplit(" as job ", 1)[1].rstrip(".")
        return None

    def checks(self) -> None:
        checks = self.report["checks"]
        unauthenticated, _ = call(RENDERER, "GET", "/api/renderer/identity")
        hidden, _ = call(RENDERER, "GET", "/api/projects", headers={"Authorization": f"Bearer {self.token}"})
        checks["rendererGate"] = {"withoutToken": unauthenticated, "projectsWithToken": hidden,
                                  "ok": unauthenticated == 401 and hidden == 404}
        for name, quality, size in (("draft-480p", "preview", (854, 480)), ("final-1080p", "production", (1920, 1080))):
            job, seen = self.follow(self.render(scene(1, quality)))
            checks[name] = {"status": job["status"], "message": job["message"], "stages": seen}
            if job["status"] == "succeeded":
                checks[name].update(self.collect(name, job["id"], size))
            else:
                checks[name]["ok"] = False
                checks[name]["logs"] = json.loads(call(EDITOR, "GET", f"/api/renders/{job['id']}/logs")[1])["logs"][-4000:]
            remote = self.remote_id(job["id"])
            checks[name]["rendererCopyRemoved"] = remote is not None and not self.renderer_has(remote)

        job_id = self.render(scene(40, "preview"))
        wait_until(lambda: json.loads(call(EDITOR, "GET", f"/api/renders/{job_id}")[1])["stage"] == "running", 300,
                   "the long render to start")
        remote = self.remote_id(job_id)
        cancelled = json.loads(call(EDITOR, "POST", f"/api/renders/{job_id}/cancel", {})[1])
        gone = wait_until(lambda: remote and not self.renderer_has(remote), 120, "the renderer to drop the job")
        checks["cancel"] = {"status": cancelled["status"], "rendererCopyRemoved": bool(gone),
                            "ok": cancelled["status"] == "cancelled" and bool(gone)}

        job_id = self.render(scene(8, "preview"))
        wait_until(lambda: json.loads(call(EDITOR, "GET", f"/api/renders/{job_id}")[1])["status"] == "running", 300,
                   "the restart render to start")
        run("docker", "restart", "renderer-smoke-editor")
        self.wait_for_editor()
        job, seen = self.follow(job_id)
        checks["editorRestart"] = {"status": job["status"], "stagesAfterRestart": seen}
        checks["editorRestart"]["ok"] = job["status"] == "succeeded" and self.collect(
            "after-restart", job_id, (854, 480))["ok"]

    def down(self) -> None:
        subprocess.run(["docker", "logs", "--tail", "200", "renderer-smoke-editor"], capture_output=True)
        subprocess.run(["docker", "rm", "-f", "renderer-smoke-editor"], capture_output=True)
        try:
            (self.evidence / "renderer.log").write_text(self.compose("logs", "--no-color", "--tail", "400", "api",
                                                                     "render-worker"), encoding="utf-8")
            self.compose("down", "-v", "--remove-orphans")
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass
        if getattr(self, "broker", None) is not None:
            self.broker.terminate()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    arguments = parser.parse_args()
    if os.geteuid() != 0:
        sys.exit("Run as root: the sandbox broker and its socket directory need group 10001.")
    smoke = Smoke(arguments.state.resolve(), arguments.evidence.resolve())
    started = time.monotonic()
    try:
        smoke.up()
        smoke.checks()
    except Exception as error:
        smoke.report["error"] = f"{type(error).__name__}: {error}"
    finally:
        smoke.report["seconds"] = round(time.monotonic() - started)
        smoke.report["ok"] = "error" not in smoke.report and all(item.get("ok") for item in smoke.report["checks"].values())
        (smoke.evidence / "renderer-smoke.json").write_text(json.dumps(smoke.report, indent=2), encoding="utf-8")
        smoke.down()
    print(json.dumps({key: value.get("ok") if isinstance(value, dict) else value
                      for key, value in smoke.report["checks"].items()}, indent=1))
    if not smoke.report["ok"]:
        print(json.dumps(smoke.report, indent=1)[-6000:])
        sys.exit(1)


if __name__ == "__main__":
    main()
