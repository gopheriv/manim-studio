"""Launch the personal Manim Studio workspace for this Windows account.

Installed as %LOCALAPPDATA%\\Manim Studio Local\\studio.py (see deploy/windows/install_release.py). The editor runs on
http://manim-studio.localhost:8765, bound to 127.0.0.1 and unlocked only by the desktop shortcut's one-time ticket.
Renders go to your private renderer (docs/private-renderer.md); Manim never runs on this PC.

    pythonw studio.py open    # start if needed, then open the browser (the desktop shortcut)
    python  studio.py start   # start without a browser
    python  studio.py stop    # stop the editor

Files next to this script:
    release.txt      the installed release folder to run (for example 1a2b3c4)
    launch.key       the random key that signs shortcut tickets and sessions
    workspace\\       projects, render history and verified MP4s
    renderer.env     MANIM_STUDIO_RENDERER_URL=http://100.x.y.z:8000 and MANIM_STUDIO_RENDERER_NAME=...
    renderer.token   the renderer's bearer token (one line; never shown in the editor or logs)
    studio.log       launcher and server log
"""
from __future__ import annotations

import ctypes
import hashlib
import hmac
import http.client
import msvcrt
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import traceback
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEY_FILE = HERE / "launch.key"
LOG_FILE = HERE / "studio.log"
RENDERER_ENV = HERE / "renderer.env"
RENDERER_TOKEN = HERE / "renderer.token"
PORT = 8765
HOST = f"manim-studio.localhost:{PORT}"
ORIGIN = f"http://{HOST}"
COOKIE = "manim_studio_personal"
SESSION_AGE = 12 * 60 * 60
HANDOFF_AGE = 120
CHALLENGE = re.compile(r"^[a-f0-9]{24}$")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
RENDERER_SETTINGS = {"MANIM_STUDIO_RENDERER_URL", "MANIM_STUDIO_RENDERER_NAME"}


def release_dir() -> Path:
    name = (HERE / "release.txt").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9a-f]{7,40}", name) or not (HERE / name).is_dir():
        raise RuntimeError(f"release.txt must name an installed release folder in {HERE}.")
    return HERE / name


def renderer_settings() -> dict[str, str]:
    """MANIM_STUDIO_RENDERER_URL and _NAME from renderer.env; anything else in the file is ignored."""
    settings = {"MANIM_STUDIO_RENDERER_URL": "", "MANIM_STUDIO_RENDERER_NAME": ""}
    if RENDERER_ENV.is_file():
        for line in RENDERER_ENV.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.strip().partition("=")
            if separator and not key.startswith("#") and key.strip() in RENDERER_SETTINGS:
                settings[key.strip()] = value.strip().strip('"')
    return settings


def proof(key: bytes, purpose: str, value: str) -> str:
    return hmac.new(key, f"{purpose}:{value}".encode("ascii"), hashlib.sha256).hexdigest()


def ticket(key: bytes, purpose: str, max_age: int) -> str:
    value = f"{int(time.time()) + max_age}.{secrets.token_urlsafe(18)}"
    return f"{value}.{proof(key, purpose, value)}"


def valid_ticket(key: bytes, purpose: str, value: str, max_age: int) -> bool:
    parts = value.split(".")
    if (len(parts) != 3 or not re.fullmatch(r"[0-9]{1,12}", parts[0])
            or not re.fullmatch(r"[a-zA-Z0-9_-]{24}", parts[1])
            or not re.fullmatch(r"[a-f0-9]{64}", parts[2])):
        return False
    now = int(time.time())
    return now <= int(parts[0]) <= now + max_age and hmac.compare_digest(
        parts[2], proof(key, purpose, ".".join(parts[:2])),
    )


def private_request(path: str, *, method: str = "GET", authorization: str | None = None) -> tuple[int, str]:
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=1)
    headers = {"Host": HOST}
    if authorization:
        headers["Authorization"] = f"Bearer {authorization}"
    try:
        conn.request(method, path, headers=headers)
        response = conn.getresponse()
        return response.status, response.read(256).decode("utf-8", errors="replace")
    finally:
        conn.close()


def listening(key: bytes) -> bool:
    challenge = secrets.token_hex(12)
    try:
        status, value = private_request(f"/_personal/check/{challenge}")
    except (OSError, http.client.HTTPException):
        return False
    return status == 200 and hmac.compare_digest(value, proof(key, "check", challenge))


def wait_for_studio(key: bytes, process=None) -> None:
    end = time.monotonic() + 90
    while not listening(key):
        if (process is not None and process.poll() is not None) or time.monotonic() > end:
            raise RuntimeError(f"Manim Studio did not start. See {LOG_FILE}.")
        time.sleep(0.25)


def open_studio(key: bytes, *, browser: bool) -> None:
    if not listening(key):
        with (HERE / "launcher.lock").open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                wait_for_studio(key)
            else:
                if not listening(key):
                    with socket.socket() as blocker:
                        try:
                            blocker.bind(("127.0.0.1", PORT))
                        except OSError as error:
                            raise RuntimeError(f"Port {PORT} is occupied by another app.") from error
                    release = release_dir()  # The server runs in the installed release's own environment.
                    executable = release / "services" / "api" / ".venv" / "Scripts" / "python.exe"
                    with LOG_FILE.open("ab") as log:
                        process = subprocess.Popen(
                            [str(executable), str(Path(__file__).resolve()), "serve"],
                            cwd=release, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                    wait_for_studio(key, process)
    if browser:
        webbrowser.open(f"{ORIGIN}/_personal/open#{ticket(key, 'open', HANDOFF_AGE)}")


CONNECT_SCRIPT = """const code = location.hash.slice(1);
history.replaceState(null, '', location.pathname);
if (code) {
  fetch('/_personal/connect', {method: 'POST', body: code, redirect: 'error'})
    .then((response) => {
      if (!response.ok) throw new Error('Open the app again from your Windows shortcut.');
      location.replace('/');
    })
    .catch((error) => { document.querySelector('p').textContent = error.message; });
} else {
  document.querySelector('p').textContent = 'Open Manim Studio from your Windows shortcut.';
}"""
START_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Manim Studio</title><main><h1>Manim Studio</h1><p>Opening your workspace…</p></main>
<script src="/_personal/connect.js" defer></script>"""
LOCK_PAGE = """<!doctype html><meta charset="utf-8"><title>Manim Studio</title>
<main><h1>Manim Studio</h1><p>Open Manim Studio from your Windows shortcut to unlock your workspace.</p></main>"""


def serve(key: bytes) -> None:
    release = release_dir()
    for name in ("DATABASE_URL", "OPENAI_API_KEY", "MANIM_STUDIO_API_TOKEN", "MANIM_STUDIO_QDRANT_URL",
                 "MANIM_STUDIO_ROLE", "MANIM_STUDIO_RENDERER_TOKEN_FILE", *RENDERER_SETTINGS):
        os.environ.pop(name, None)
    os.environ.update({
        "MANIM_STUDIO_DATA_DIR": str(HERE / "workspace"),
        "MANIM_STUDIO_ACCESS_MODE": "local",
        "MANIM_STUDIO_AUTO_CREATE_SCHEMA": "true",
        "MANIM_STUDIO_SELF_SIGNUP": "false",
        "MANIM_STUDIO_ARTIFACT_STORE": "local",
        # Every render and still frame goes to the private renderer; this PC never starts Manim.
        "MANIM_STUDIO_RENDER_QUEUE": "remote",
        "MANIM_STUDIO_API_DOCS_CACHE": str(release / "manim-api-docs.json"),
        "MANIM_STUDIO_LLM_PROVIDER": "disabled",
        "MANIM_STUDIO_VISION_PROVIDER": "disabled",
        "MANIM_STUDIO_EMBEDDING_PROVIDER": "none",
        **renderer_settings(),
    })
    if RENDERER_TOKEN.is_file():
        os.environ["MANIM_STUDIO_RENDERER_TOKEN_FILE"] = str(RENDERER_TOKEN)
    sys.path.insert(0, str(release / "services" / "api"))

    import uvicorn
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
    from starlette.staticfiles import StaticFiles

    from app.main import app

    used_handoffs: dict[str, int] = {}
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, access_log=False, proxy_headers=False))

    async def check(request: Request) -> Response:
        challenge = request.path_params["challenge"]
        if not CHALLENGE.fullmatch(challenge):
            return Response(status_code=404)
        return PlainTextResponse(proof(key, "check", challenge))

    async def open_page(_request: Request) -> Response:
        return HTMLResponse(START_PAGE, headers={"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'"})

    async def connect_script(_request: Request) -> Response:
        return Response(CONNECT_SCRIPT, media_type="text/javascript")

    async def connect(request: Request) -> Response:
        if request.headers.get("origin") != ORIGIN:
            return Response(status_code=403)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 110:
                return Response(status_code=413)
            body.extend(chunk)
        value = body.decode("ascii", errors="replace")
        if not valid_ticket(key, "open", value, HANDOFF_AGE) or value in used_handoffs:
            return Response(status_code=401)
        for used, expires in list(used_handoffs.items()):
            if expires < time.time():
                del used_handoffs[used]
        used_handoffs[value] = int(value.split(".", 1)[0])
        response = Response(status_code=204)
        response.set_cookie(
            COOKIE, ticket(key, "session", SESSION_AGE), max_age=SESSION_AGE,
            secure=True, httponly=True, samesite="strict",
        )
        return response

    async def stop(request: Request) -> Response:
        value = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not valid_ticket(key, "stop", value, HANDOFF_AGE):
            return Response(status_code=403)
        server.should_exit = True
        return Response(status_code=204)

    @app.middleware("http")
    async def only_this_workspace(request: Request, call_next):
        if request.headers.get("host") != HOST:
            return Response(status_code=400)
        path = request.url.path.rstrip("/")
        if not path.startswith("/_personal/"):
            if not valid_ticket(key, "session", request.cookies.get(COOKIE, ""), SESSION_AGE):
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Reopen Manim Studio from your Windows shortcut."}, status_code=401)
                return HTMLResponse(LOCK_PAGE, status_code=401)
            if request.method not in SAFE_METHODS and request.headers.get("origin") != ORIGIN:
                return Response(status_code=403)
            if request.method == "POST" and re.fullmatch(r"/api/ai/proposal-runs/[^/]+/render", path):
                return JSONResponse({"detail": "AI is turned off in this workspace."}, status_code=503)
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if path.startswith(("/api/", "/_personal/")) or not path:
            response.headers["Cache-Control"] = "private, no-store"
        return response

    app.add_route("/_personal/check/{challenge}", check)
    app.add_route("/_personal/open", open_page)
    app.add_route("/_personal/connect.js", connect_script)
    app.add_route("/_personal/connect", connect, methods=["POST"])
    app.add_route("/_personal/stop", stop, methods=["POST"])
    app.mount("/", StaticFiles(directory=release / "apps" / "web" / "dist", html=True))
    server.run()


def main() -> None:
    key = KEY_FILE.read_bytes()
    command = sys.argv[1] if len(sys.argv) > 1 else "open"
    if command == "serve":
        serve(key)
    elif command == "open":
        open_studio(key, browser=True)
    elif command == "start":
        open_studio(key, browser=False)
    elif command == "stop" and listening(key):
        status, _ = private_request("/_personal/stop", method="POST", authorization=ticket(key, "stop", HANDOFF_AGE))
        if status != 204:
            raise RuntimeError(f"Manim Studio could not stop (HTTP {status}).")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        with LOG_FILE.open("a", encoding="utf-8") as log:
            traceback.print_exc(file=log)
        if Path(sys.executable).name.lower() == "pythonw.exe":
            ctypes.windll.user32.MessageBoxW(None, f"Manim Studio could not start or stop. See {LOG_FILE}.", "Manim Studio", 0x10)
        raise
