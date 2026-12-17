"""A private remote renderer: another Manim Studio API started with MANIM_STUDIO_ROLE=renderer.

The editor keeps projects, history and verified MP4s on its own machine and sends each render request to the renderer
over a private network (Tailscale). Manim never starts on the editor's machine in this mode. Configuration:

* MANIM_STUDIO_RENDER_QUEUE=remote
* MANIM_STUDIO_RENDERER_URL: http://100.x.y.z:8000 (a Tailscale address), https://<machine>.<tailnet>.ts.net, or a
  loopback address for an SSH tunnel. Any other address is refused so render traffic and the token never leave the
  private network.
* MANIM_STUDIO_RENDERER_TOKEN_FILE: a file holding the renderer's bearer token (the renderer's MANIM_STUDIO_API_TOKEN).
* MANIM_STUDIO_RENDERER_NAME: an optional label shown in the editor.

The token is read only here, sent only in the Authorization header to the configured address, and never logged.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from .config import get_settings
from .observability.logging import current_request_id

RENDERER_ROLE = "renderer"
_TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
_MIN_TOKEN_LENGTH = 32
_MAX_JSON_BYTES = 8 * 1024 * 1024
_STATUS_TTL_SECONDS = 5.0
DOCS_HINT = "See docs/private-renderer.md."


def role() -> str:
    return get_settings().hosted.role


def renderer_role() -> bool:
    """This process is the private renderer: it only accepts render requests from the editor."""
    return role() == RENDERER_ROLE


def remote_queue() -> bool:
    return get_settings().render.queue_mode == "remote"


class RendererUnavailable(RuntimeError):
    """The renderer is not configured, offline, unreachable or refused this editor. The message is shown as is."""


class RendererRejected(RuntimeError):
    """The renderer answered and refused the request (for example 404 or 422)."""

    def __init__(self, status: int, detail: Any) -> None:
        self.status = status
        self.detail = detail
        super().__init__(detail if isinstance(detail, str) else f"The renderer refused the request ({status}).")


def validate_renderer_url(value: str) -> str:
    """Return the normalized base URL, or raise ValueError when the address is not private to this person."""
    parts = urlsplit(value.strip())
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or parts.path not in {"", "/"}):
        raise ValueError("MANIM_STUDIO_RENDERER_URL must be a base address such as http://100.101.102.103:8000.")
    host = parts.hostname.lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    private = host == "localhost" or (address is not None and (
        address.is_loopback or address in _TAILNET_V4 or address in _TAILNET_V6))
    tailnet_name = address is None and host.endswith(".ts.net")
    if not private and not (parts.scheme == "https" and tailnet_name):
        raise ValueError("Use the renderer's Tailscale address (http://100.x.y.z:8000), its "
                         "https://<machine>.<tailnet>.ts.net name, or a loopback SSH tunnel. Other addresses are refused "
                         "so render requests and the token stay on your private network.")
    try:
        port = parts.port
    except ValueError as error:
        raise ValueError("MANIM_STUDIO_RENDERER_URL has an invalid port.") from error
    netloc = f"[{host}]" if address is not None and address.version == 6 else host
    return f"{parts.scheme}://{netloc}{f':{port}' if port else ''}"


def read_token(path: Path) -> str:
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise RendererUnavailable(f"The renderer token file could not be read ({path}). {DOCS_HINT}") from error
    if len(token) < _MIN_TOKEN_LENGTH or any(character.isspace() or not character.isprintable() for character in token):
        raise RendererUnavailable(f"The renderer token file must hold one token of at least {_MIN_TOKEN_LENGTH} "
                                  f"characters ({path}). {DOCS_HINT}")
    return token


@dataclass(frozen=True)
class RendererConfig:
    url: str
    name: str
    token: str = field(repr=False)

    @property
    def host(self) -> str:
        return urlsplit(self.url).netloc

    @classmethod
    def from_environment(cls) -> RendererConfig:
        cfg = get_settings().render
        url = cfg.renderer_url
        token_file = cfg.renderer_token_file
        if not url or not token_file:
            raise RendererUnavailable("No renderer is connected yet. Rendering needs your private renderer machine; "
                                      f"editing, saving and Fast geometry still work. {DOCS_HINT}")
        try:
            base = validate_renderer_url(url)
        except ValueError as error:
            raise RendererUnavailable(str(error)) from error
        name = cfg.renderer_name[:60] or urlsplit(base).hostname or "renderer"
        return cls(url=base, name=name, token=read_token(Path(token_file)))


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # A redirect would send the token somewhere else.
        return None


# No proxies (a system proxy would see the token) and no redirects.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects())


class RemoteRenderer:
    def __init__(self, config: RendererConfig) -> None:
        self.config = config

    @classmethod
    def from_environment(cls) -> RemoteRenderer:
        return cls(RendererConfig.from_environment())

    @property
    def name(self) -> str:
        return self.config.name

    def _offline(self, reason: str) -> RendererUnavailable:
        return RendererUnavailable(f'Cannot reach your renderer "{self.name}" at {self.config.host} ({reason}). Check that '
                                   "the machine is on, connected to Tailscale, and that the renderer is running. "
                                   f"Editing, saving and Fast geometry still work. {DOCS_HINT}")

    def _open(self, method: str, path: str, *, body: bytes | None = None, headers: dict[str, str] | None = None,
              timeout: float = 10):
        req_headers = {
            "Authorization": f"Bearer {self.config.token}",
            "Accept": "application/json",
            "User-Agent": "manim-studio-editor",
            **(headers or {}),
        }
        if req_id := current_request_id():
            req_headers.setdefault("X-Request-ID", req_id)
        request = urllib.request.Request(self.config.url + path, data=body, method=method, headers=req_headers)
        try:
            return _OPENER.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            with error:
                raw = error.read(_MAX_JSON_BYTES)
            try:
                detail = json.loads(raw).get("detail")
            except (ValueError, AttributeError):
                detail = None
            if error.code in {401, 403}:
                raise RendererUnavailable(f'Your renderer "{self.name}" refused this editor\'s token. Copy the token from '
                                          f"the renderer into the editor's token file again. {DOCS_HINT}") from None
            if error.code >= 500 and error.code not in {503, 504}:
                message = detail if isinstance(detail, str) else f"HTTP {error.code}"
                raise RendererUnavailable(f'Your renderer "{self.name}" reported an error: {message}') from None
            # 4xx, and 503/504 with the renderer's own reason (busy, timed out, Manim missing): the caller decides.
            raise RendererRejected(error.code, detail if detail is not None else f"HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise self._offline(str(reason) or type(error).__name__) from None

    def _json(self, method: str, path: str, payload: Any = None, *, headers: dict[str, str] | None = None,
              timeout: float = 10) -> Any:
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        extra = {"Content-Type": "application/json", **(headers or {})} if body is not None else headers
        with self._open(method, path, body=body, headers=extra, timeout=timeout) as response:
            raw = response.read(_MAX_JSON_BYTES + 1)
        if len(raw) > _MAX_JSON_BYTES:
            raise RendererUnavailable(f'Your renderer "{self.name}" sent an oversized answer.')
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            raise RendererUnavailable(f'Your renderer "{self.name}" sent an answer this editor cannot read. '
                                      "Check that the address points at the Manim Studio renderer.") from None

    def identity(self, timeout: float = 4) -> dict[str, Any]:
        answer = self._json("GET", "/api/renderer/identity", timeout=timeout)
        if not isinstance(answer, dict) or answer.get("role") != RENDERER_ROLE:
            raise RendererUnavailable(f"The address {self.config.host} answers, but not as a Manim Studio renderer. "
                                      f"Start it with MANIM_STUDIO_ROLE=renderer. {DOCS_HINT}")
        return answer

    def submit(self, payload: dict[str, Any], key: str, *, production_export: bool = False) -> dict[str, Any]:
        headers = {"Idempotency-Key": key}
        if production_export:
            headers["X-Manim-Studio-Export"] = "production"
        return self._json("POST", "/api/renders", payload, headers=headers, timeout=60)

    def job(self, remote_id: str) -> dict[str, Any]:
        return self._json("GET", f"/api/renders/{quote(remote_id)}")

    def cancel(self, remote_id: str) -> dict[str, Any]:
        return self._json("POST", f"/api/renders/{quote(remote_id)}/cancel", {})

    def delete(self, remote_id: str) -> None:
        with self._open("DELETE", f"/api/renders/{quote(remote_id)}"):
            pass

    def logs(self, remote_id: str) -> str:
        answer = self._json("GET", f"/api/renders/{quote(remote_id)}/logs")
        return answer.get("logs", "") if isinstance(answer, dict) else ""

    def manifest(self, remote_id: str) -> dict[str, Any]:
        return self._json("GET", f"/api/renders/{quote(remote_id)}/manifest")

    def download(self, remote_id: str, destination: Path, expected_size: int) -> tuple[str, int]:
        """Stream the MP4 to `destination`, never accepting more than the manifest's size. Returns (sha256, size)."""
        digest, size = hashlib.sha256(), 0
        with self._open("GET", f"/api/renders/{quote(remote_id)}/artifacts", timeout=60) as response, \
                destination.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > expected_size:
                    raise RendererUnavailable("The renderer sent a larger file than its manifest describes.")
                digest.update(chunk)
                output.write(chunk)
        return digest.hexdigest(), size

    def preview_frame(self, payload: dict[str, Any], timeout: float) -> tuple[bytes, dict[str, str]]:
        body = json.dumps(payload, separators=(",", ":")).encode()
        with self._open("POST", "/api/graphs/preview-frame", body=body, timeout=timeout,
                        headers={"Content-Type": "application/json", "Accept": "image/png"}) as response:
            image = response.read(32 * 1024 * 1024 + 1)
            headers = {key: value for key, value in response.headers.items()
                       if key.lower() in {"x-preview-duration-ms", "x-preview-time"}}
        if len(image) > 32 * 1024 * 1024 or not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RendererUnavailable("The renderer sent an invalid preview frame.")
        return image, headers


_status_lock = threading.Lock()
_status_cache: tuple[float, dict[str, Any]] | None = None


def renderer_status(*, refresh: bool = False) -> dict[str, Any]:
    """What the editor shows about rendering. Cached briefly so the editor can poll it cheaply."""
    global _status_cache
    if not remote_queue():
        return {"mode": "local", "configured": True, "online": True, "available": True, "name": None, "detail": None}
    with _status_lock:
        now = time.monotonic()
        if not refresh and _status_cache is not None and now - _status_cache[0] < _STATUS_TTL_SECONDS:
            return _status_cache[1]
        status: dict[str, Any] = {"mode": "remote", "configured": False, "online": False, "available": False,
                                  "name": None, "host": None, "detail": None, "manimCE": None, "sandbox": None,
                                  "compatible": None}
        try:
            renderer = RemoteRenderer.from_environment()
            status.update(configured=True, name=renderer.name, host=renderer.config.host)
            identity = renderer.identity()
            from .compiler import compiler_version

            compatible = identity.get("compilerVersion") == compiler_version()
            status.update(online=True, available=compatible and bool(identity.get("manimCE")), compatible=compatible,
                          manimCE=identity.get("manimCE"), sandbox=identity.get("sandbox"))
            if not identity.get("manimCE"):
                status["detail"] = f'Your renderer "{renderer.name}" is running but ManimCE is not installed there.'
            elif not compatible:
                status["detail"] = (f'Your renderer "{renderer.name}" runs a different Manim Studio release than this '
                                    "editor, so its videos would not match your scenes. Update both to the same commit. "
                                    f"{DOCS_HINT}")
        except (RendererUnavailable, RendererRejected) as error:
            status["detail"] = str(error)
        _status_cache = (now, status)
        return status


def require_available_renderer() -> RemoteRenderer:
    """The configured renderer when it is online and compatible; otherwise RendererUnavailable with the reason."""
    status = renderer_status()
    if not status["available"]:
        status = renderer_status(refresh=True)  # The cached answer may predate the renderer coming back.
    if not status["available"]:
        raise RendererUnavailable(status["detail"] or "Your renderer is unavailable.")
    return RemoteRenderer.from_environment()


def forget_status() -> None:
    global _status_cache
    with _status_lock:
        _status_cache = None
