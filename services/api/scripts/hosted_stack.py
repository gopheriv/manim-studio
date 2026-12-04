"""Start, inspect and remove a disposable, loopback-only hosted stack on a Linux Docker host.

The stack follows docs/HOSTED_BETA.md: one release image ID for the API, render worker and
sandbox broker, the hosted Compose overlay, HTTPS on loopback and invite-only accounts created
with the operator CLI. Generated secrets stay in a private state directory and are never printed.

    sudo python3 services/api/scripts/hosted_stack.py up --state /srv/m2m/relcheck --ai fixture
    sudo python3 services/api/scripts/hosted_stack.py down --state /srv/m2m/relcheck --volumes

Run it as root (or under sudo): the sandbox broker and the socket directory need group 10001.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

REPO = Path(__file__).resolve().parents[3]
SANDBOX_GID = 10001
NGINX_GID = 101
FIXTURE_IMAGE = "node:22.22.2-alpine"
# Inherited variables would override the env file, so the stack only sees what this script writes.
SCRUBBED_PREFIXES = ("MANIM_STUDIO_", "POSTGRES_", "AWS_", "OPENAI_", "COMPOSE_")
AI_FIXTURE_ENV = {
    "OPENAI_API_KEY": "fixture-only",
    "MANIM_STUDIO_LLM_PROVIDER": "openai",
    "MANIM_STUDIO_LLM_MODEL": "fixture-proposal",
    "MANIM_STUDIO_LLM_MODEL_FALLBACKS": "",
    "MANIM_STUDIO_ACCOUNT_BILLING_MODEL": "fixture-proposal",
    "MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION": "1",
    "MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION": "4",
    "MANIM_STUDIO_OPENAI_BASE_URL": "http://ai-fixture:8023/v1",
    "MANIM_STUDIO_PIPELINE_VISION": "off",
}


def run(*command: str, check: bool = True, capture: bool = True, timeout: int = 120, **kwargs) -> str:
    result = subprocess.run(command, check=check, text=True, timeout=timeout,
                            stdout=subprocess.PIPE if capture else None, **kwargs)
    return (result.stdout or "").strip()


class Stack:
    """A Compose project and its private state directory."""

    def __init__(self, state: Path) -> None:
        self.state = state.resolve()
        metadata = self.state / "stack.json"
        self.meta: dict = json.loads(metadata.read_text()) if metadata.exists() else {}

    @property
    def project(self) -> str:
        return self.meta["project"]

    @property
    def origin(self) -> str:
        return self.meta["origin"]

    @property
    def source(self) -> Path:
        return Path(self.meta.get("source", REPO))

    def environment(self) -> dict[str, str]:
        return {name: value for name, value in os.environ.items() if not name.startswith(SCRUBBED_PREFIXES)}

    def compose_command(self, *arguments: str) -> list[str]:
        files = ["-f", str(self.source / "docker-compose.yml"), "-f", str(self.source / "docker-compose.hosted.yml"),
                 "-f", str(self.state / "compose.override.yml")]
        return ["docker", "compose", "-p", self.project, "--project-directory", str(self.source),
                "--env-file", str(self.state / "stack.env"), *files, *arguments]

    def compose(self, *arguments: str, check: bool = True, capture: bool = True, timeout: int = 300,
                input: str | None = None) -> str:
        return run(*self.compose_command(*arguments), check=check, capture=capture, timeout=timeout,
                   env=self.environment(), input=input)

    def ssl_context(self) -> ssl.SSLContext:
        # Trust exactly the stack's own certificate instead of disabling verification.
        return ssl.create_default_context(cafile=str(self.state / "tls" / "site.crt"))

    def save(self) -> None:
        write_private(self.state / "stack.json", json.dumps(self.meta, indent=2) + "\n", mode=0o644)


def write_private(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.chmod(path, mode)


def image_id(reference: str) -> str:
    return run("docker", "image", "inspect", "--format", "{{.Id}}", reference)


def build_images(source: Path, tag: str) -> tuple[str, str]:
    api, web = f"manim-studio-render:{tag}", f"manim-studio-web:{tag}"
    run("docker", "build", "-q", "-f", "Dockerfile.api", "-t", api, ".", cwd=source, timeout=3600)
    run("docker", "build", "-q", "-f", "Dockerfile.web", "-t", web, ".", cwd=source, timeout=3600)
    return api, web


def make_tls(stack: Stack, api_image: str) -> None:
    tls = stack.state / "tls"
    tls.mkdir(mode=0o755, exist_ok=True)
    script = ("openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj /CN=localhost "
              "-addext subjectAltName=DNS:localhost,IP:127.0.0.1 -keyout /tls/site.key -out /tls/site.crt 2>/dev/null "
              f"&& chown 0:{NGINX_GID} /tls/site.key && chmod 0640 /tls/site.key && chmod 0644 /tls/site.crt")
    run("docker", "run", "--rm", "--network", "none", "--user", "0", "-v", f"{tls}:/tls", "--entrypoint", "sh",
        api_image, "-c", script)


def broker_unit(stack: Stack) -> str:
    return f"manim-studio-broker-{stack.project}"


def systemd_available() -> bool:
    return Path("/run/systemd/system").is_dir() and shutil.which("systemd-run") is not None


def start_broker(stack: Stack, api_image_id: str) -> None:
    """Run the broker like deploy/systemd/manim-studio-broker.service where systemd exists, else as a process."""
    sandbox = stack.state / "sandbox"
    sandbox.mkdir(exist_ok=True)
    os.chown(sandbox, 0, SANDBOX_GID)
    os.chmod(sandbox, 0o750)
    socket = sandbox / "sandbox.sock"
    socket.unlink(missing_ok=True)
    command = [sys.executable, str(stack.source / "services/api/app/sandbox_transport.py"), "serve", str(socket), api_image_id]
    if systemd_available():
        # Restart=always, as in production, so the restart drill can kill it and expect it back.
        # A killed broker leaves its socket file behind, so each start clears it first (ExecStartPre in production).
        run("systemd-run", f"--unit={broker_unit(stack)}", "--collect", "--property=Restart=always",
            "--property=RestartSec=1", "/bin/sh", "-c", 'rm -f "$1" && shift && exec "$@"', "broker",
            str(socket), *command)
        stack.meta["broker"] = {"supervisor": "systemd", "unit": broker_unit(stack)}
    else:
        log = open(stack.state / "broker.log", "ab")  # noqa: SIM115 - the broker owns it after the fork.
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        write_private(stack.state / "broker.pid", f"{process.pid}\n", mode=0o644)
        stack.meta["broker"] = {"supervisor": "process"}
    stack.save()
    deadline = time.monotonic() + 20
    while not socket.exists():
        if time.monotonic() > deadline:
            raise RuntimeError("The sandbox broker did not create its socket.")
        time.sleep(0.2)


def stop_broker(stack: Stack) -> None:
    if stack.meta.get("broker", {}).get("supervisor") == "systemd":
        subprocess.run(["systemctl", "stop", stack.meta["broker"]["unit"]], check=False, capture_output=True)
    pid_file = stack.state / "broker.pid"
    if pid_file.exists():
        try:
            os.killpg(int(pid_file.read_text()), signal.SIGTERM)
        except ProcessLookupError:
            pass
        pid_file.unlink()
    (stack.state / "sandbox" / "sandbox.sock").unlink(missing_ok=True)


def write_compose_files(stack: Stack, postgres_password: str) -> None:
    meta = stack.meta
    api_image_id, web_image_id = meta["apiImageId"], meta["webImageId"]
    values = {
        "POSTGRES_PASSWORD": postgres_password,
        # The restricted manim_app role used by the API and workers; migrate keeps the superuser.
        "MANIM_STUDIO_DB_APP_PASSWORD": secrets.token_urlsafe(24),
        "MANIM_STUDIO_PUBLIC_ORIGIN": stack.origin,
        "MANIM_STUDIO_SANDBOX_DIR": str(stack.state / "sandbox"),
        "MANIM_STUDIO_TLS_DIR": str(stack.state / "tls"),
        "MANIM_STUDIO_WEB_BIND": "127.0.0.1",
        "MANIM_STUDIO_WEB_TLS_PORT": str(meta["port"]),
        "MANIM_STUDIO_ACCOUNT_STORAGE_BYTES": str(meta["storageBytes"]),
        "MANIM_STUDIO_ACCOUNT_QUEUED_RENDERS": str(meta["queuedRenders"]),
    }
    if meta["ai"] == "fixture":
        values.update(AI_FIXTURE_ENV)
    write_private(stack.state / "stack.env", "".join(f"{key}={value}\n" for key, value in values.items()))
    images = {"migrate": api_image_id, "api": api_image_id, "render-worker": api_image_id, "web": web_image_id}
    services: dict[str, dict] = {name: {"image": image, "pull_policy": "never"} for name, image in images.items()}
    if meta["ai"] == "fixture":
        # Dense retrieval would call the fixture for embeddings; keyword retrieval is enough for the checks.
        services["api"]["environment"] = {"MANIM_STUDIO_QDRANT_URL": ""}
        services["ai-fixture"] = {
            "image": FIXTURE_IMAGE, "pull_policy": "missing", "user": "1000:1000", "read_only": True,
            "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"], "mem_limit": "128m",
            "command": ["node", "/fixture/proposal-provider.mjs", "8023", "0.0.0.0"],
            "volumes": [f"{stack.source / 'e2e/fixtures/proposal-provider.mjs'}:/fixture/proposal-provider.mjs:ro"],
            "networks": ["studio-internal"],
        }
    # JSON is valid YAML, so no YAML library is needed on the host.
    write_private(stack.state / "compose.override.yml", json.dumps({"services": services}, indent=2) + "\n", mode=0o644)


def verify_private_ingress(stack: Stack) -> dict:
    """Only the TLS listener is published, and only on loopback."""
    published = {}
    raw = stack.compose("ps", "--format", "json")
    containers = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines() if line]
    for container in containers:
        ports = [item for item in container.get("Publishers") or [] if item.get("PublishedPort")]
        if ports:
            published[container["Service"]] = [f"{item['URL']}:{item['PublishedPort']}->{item['TargetPort']}" for item in ports]
    expected = {"web": [f"127.0.0.1:{stack.meta['port']}->8443"]}
    if published != expected:
        raise AssertionError(f"Unexpected published ports: {published}")
    return published


def wait_for_health(stack: Stack, timeout: int = 180) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urlopen(f"{stack.origin}/api/health", context=stack.ssl_context(), timeout=10) as response:
                health = json.loads(response.read())
            if health.get("databaseReady"):
                return health
        except OSError:
            if time.monotonic() > deadline:
                raise
        time.sleep(2)


def create_accounts(stack: Stack, keys: list[str]) -> None:
    accounts_file = stack.state / "accounts.json"
    existing = json.loads(accounts_file.read_text())["accounts"] if accounts_file.exists() else {}
    for key in keys:
        if key in existing:
            continue
        username = f"relcheck-{key}-{secrets.token_hex(3)}"
        password = secrets.token_urlsafe(24)
        # The CLI prompts twice; without a terminal, getpass reads both answers from standard input.
        result = subprocess.run(stack.compose_command("exec", "-T", "api", "python", "-m", "app.manage_accounts",
                                                      "create", username), input=f"{password}\n{password}\n",
                                text=True, capture_output=True, timeout=60, env=stack.environment())
        if result.returncode or "Account created." not in result.stdout:
            # The CLI's prompts and warnings never contain the password.
            raise RuntimeError(f"Could not create account {key}: {result.stdout.strip()} {result.stderr.strip()[-400:]}")
        existing[key] = {"username": username, "password": password}
    write_private(accounts_file, json.dumps({"origin": stack.origin, "accounts": existing}, indent=2) + "\n")


def host_facts() -> dict:
    info = json.loads(run("docker", "info", "--format", "{{json .}}"))
    return {
        "kernel": info.get("KernelVersion"), "os": info.get("OperatingSystem"), "dockerServer": info.get("ServerVersion"),
        "compose": run("docker", "compose", "version", "--short"), "cgroupVersion": info.get("CgroupVersion"),
        "cgroupDriver": info.get("CgroupDriver"), "cpus": info.get("NCPU"), "memoryBytes": info.get("MemTotal"),
        "warnings": info.get("Warnings") or [],
    }


def prepare_stack(state: Path, *, project: str, port: int, source: Path, api_image: str | None, web_image: str | None,
                  ai: str = "disabled", storage_bytes: int = 2 * 1024 ** 3, queued_renders: int = 4, tag: str = "beta",
                  postgres_password: str | None = None) -> Stack:
    """Write the configuration, TLS material and broker for a stack without starting Compose services.

    Pass postgres_password to attach to existing volumes, such as a migrated legacy workspace."""
    if os.geteuid() != 0:
        sys.exit("Run as root: the sandbox broker and its socket directory need group 10001.")
    if run("docker", "info", "--format", "{{.OSType}}") != "linux":
        sys.exit("A Linux Docker daemon is required.")
    if (state / "stack.json").exists():
        sys.exit(f"{state} already holds a stack. Remove it with 'down --volumes' first.")
    state.mkdir(parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    stack = Stack(state)
    source = source.resolve()
    stack.meta = {"project": project, "origin": f"https://localhost:{port}", "port": port, "source": str(source),
                  "ai": ai, "storageBytes": storage_bytes, "queuedRenders": queued_renders}
    if api_image is None or web_image is None:
        api_image, web_image = build_images(source, tag)
    stack.meta.update(apiImage=api_image, apiImageId=image_id(api_image), webImage=web_image,
                      webImageId=image_id(web_image), host=host_facts())
    if ai == "fixture":
        run("docker", "pull", "-q", FIXTURE_IMAGE, timeout=600)
        stack.meta["aiFixtureImage"] = run("docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", FIXTURE_IMAGE)
    stack.save()
    make_tls(stack, stack.meta["apiImageId"])
    write_compose_files(stack, postgres_password or secrets.token_urlsafe(24))
    start_broker(stack, stack.meta["apiImageId"])
    return stack


def launch(stack: Stack, accounts: list[str]) -> None:
    """Start every service, confirm private ingress and health, then create any missing accounts."""
    started = time.monotonic()
    stack.compose("up", "-d", "--no-build", "--wait", capture=False, timeout=900)
    stack.meta["published"] = verify_private_ingress(stack)
    health = wait_for_health(stack)
    stack.meta["startSeconds"] = round(time.monotonic() - started, 1)
    stack.meta["health"] = {key: health.get(key) for key in ("databaseReady", "manimCE", "ffmpeg")}
    stack.save()
    if accounts:
        create_accounts(stack, accounts)


def up(args: argparse.Namespace) -> None:
    stack = prepare_stack(Path(args.state), project=args.project, port=args.port, source=Path(args.source),
                          api_image=args.api_image, web_image=args.web_image, ai=args.ai,
                          storage_bytes=args.storage_bytes, queued_renders=args.queued_renders, tag=args.tag)
    launch(stack, [key for key in args.accounts.split(",") if key])
    print(json.dumps({key: stack.meta[key] for key in ("project", "origin", "apiImageId", "webImageId", "published",
                                                      "startSeconds")}, indent=2))
    print(f"Accounts file: {stack.state / 'accounts.json'} (mode 0600; contents not printed)")


def down(args: argparse.Namespace) -> None:
    stack = Stack(Path(args.state))
    if not stack.meta:
        sys.exit(f"No stack metadata in {args.state}.")
    command = ["down", "--remove-orphans"] + (["--volumes"] if args.volumes else [])
    stack.compose(*command, check=False, capture=False, timeout=300)
    stop_broker(stack)
    leftovers = run("docker", "ps", "-aq", "--filter", "name=manim-job-")
    if leftovers:
        print(f"Warning: sandbox containers remain: {leftovers.split()}", file=sys.stderr)
    if args.volumes:
        (stack.state / "stack.json").rename(stack.state / f"stack.{int(time.time())}.removed.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("up", help="build or reuse images, start the broker and the hosted stack")
    start.add_argument("--state", required=True, help="private directory for secrets, TLS and the broker socket")
    start.add_argument("--project", default="m2m-relcheck")
    start.add_argument("--port", type=int, default=8453)
    start.add_argument("--source", default=str(REPO), help="checkout whose Compose files and broker are used")
    start.add_argument("--tag", default="beta", help="image tag when building from --source")
    start.add_argument("--api-image", help="prebuilt Dockerfile.api image for the API, worker and broker")
    start.add_argument("--web-image", help="prebuilt Dockerfile.web image")
    start.add_argument("--ai", choices=("disabled", "fixture"), default="disabled",
                       help="'fixture' serves e2e/fixtures/proposal-provider.mjs as a private, synthetic provider")
    start.add_argument("--storage-bytes", type=int, default=2 * 1024 ** 3)
    start.add_argument("--queued-renders", type=int, default=4)
    start.add_argument("--accounts", default="a,b,quota", help="comma-separated account keys; empty for none")
    start.set_defaults(handler=up)
    stop = commands.add_parser("down", help="stop the stack and the broker")
    stop.add_argument("--state", required=True)
    stop.add_argument("--volumes", action="store_true", help="also delete the stack's database and artifact volumes")
    stop.set_defaults(handler=down)
    accounts = commands.add_parser("accounts", help="create more accounts in a running stack")
    accounts.add_argument("--state", required=True)
    accounts.add_argument("keys")
    accounts.set_defaults(handler=lambda args: create_accounts(Stack(Path(args.state)), args.keys.split(",")))
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
