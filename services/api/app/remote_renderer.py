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
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from .config import get_settings
from .engine import renderer_capabilities
from .observability.logging import current_request_id
from .storage import data_root

RENDERER_ROLE = "renderer"
_RUNTIME_QUEUE_MODES = frozenset({"local", "remote"})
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


def local_renderer_configurable() -> bool:
    """Only local single-user workspaces can reconfigure local/remote renderer settings from the UI.

    Deployments with an explicit Celery or worker queue keep the queue they were started with.
    """
    settings = get_settings()
    return (
        settings.hosted.access_mode == "local"
        and not renderer_role()
        and settings.render.queue_mode.lower() in _RUNTIME_QUEUE_MODES
    )


def _runtime_config_path() -> Path:
    return data_root() / "renderer_runtime.json"


def _runtime_token_path() -> Path:
    return data_root() / "renderer_runtime.token"


def read_runtime_override() -> dict[str, Any]:
    if not local_renderer_configurable():
        return {}
    path = _runtime_config_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def effective_default_backend() -> Literal["auto", "cairo", "opengl"]:
    return resolve_renderer_config().default_backend


def effective_default_formulas(tex: bool | None) -> Literal["latex", "builtin"]:
    """The formula engine chosen in the renderer settings. Without a choice: LaTeX, or the built-in typesetter on a
    renderer that is known to have no LaTeX (`tex` is False), so a fresh installation can render every example."""
    return resolve_renderer_config().default_formulas or ("builtin" if tex is False else "latex")


def target_capabilities() -> dict[str, Any] | None:
    """What the renderer of new jobs can do, or None when it is not known here: a hosted worker or a sandbox."""
    if remote_queue():
        status = renderer_status()
        backends = status.get("backends")
        if not isinstance(backends, dict):
            return None
        return {"tex": status.get("latex"), **backends}
    from .rendering import sandbox_required

    if resolve_queue_mode() != "local" or sandbox_required():
        return None
    return renderer_capabilities()


@dataclass(frozen=True)
class ResolvedRendererConfig:
    """Renderer settings after layering the local runtime override (data/renderer_runtime.json) over the environment.

    This is the single source of truth for the startup queue, the default backend, and the remote renderer address,
    so a restart after switching to remote rendering in the editor resumes in remote mode.
    """

    queue_mode: str
    default_backend: Literal["auto", "cairo", "opengl"]
    default_formulas: Literal["latex", "builtin"] | None  # None: not chosen, see effective_default_formulas.
    url: str | None
    name: str | None
    token_file: str | None
    overridden: bool


def resolve_renderer_config() -> ResolvedRendererConfig:
    cfg = get_settings().render
    env_mode = (cfg.queue_mode or "local").lower()
    override = read_runtime_override() if env_mode in _RUNTIME_QUEUE_MODES else {}
    override_mode = override.get("queueMode")
    queue_mode = override_mode if override_mode in _RUNTIME_QUEUE_MODES else env_mode
    backend = override.get("defaultBackend")
    default_backend: Literal["auto", "cairo", "opengl"] = backend if backend in {"auto", "cairo", "opengl"} else "cairo"

    formulas = override.get("defaultFormulas")

    def _layered(key: str, env_value: str | None) -> str | None:
        value = override.get(key) or env_value or ""
        return str(value).strip() or None

    return ResolvedRendererConfig(
        queue_mode=queue_mode,
        default_backend=default_backend,
        default_formulas=formulas if formulas in {"latex", "builtin"} else None,
        url=_layered("url", cfg.renderer_url),
        name=_layered("name", cfg.renderer_name),
        token_file=_layered("tokenFile", cfg.renderer_token_file),
        overridden=bool(override),
    )


def resolve_queue_mode() -> str:
    """The queue a new RenderManager starts with: explicit celery/worker modes win, then the runtime override."""
    return resolve_renderer_config().queue_mode


def _remote_config_summary() -> dict[str, Any]:
    resolved = resolve_renderer_config()
    has_token = False
    if resolved.token_file:
        try:
            read_token(Path(resolved.token_file))
            has_token = True
        except RendererUnavailable:
            has_token = False
    return {
        "url": resolved.url,
        "name": resolved.name,
        "tokenFile": resolved.token_file,
        "hasToken": has_token,
    }


def _validate_token_string(token: str) -> str:
    cleaned = token.strip()
    if len(cleaned) < _MIN_TOKEN_LENGTH or any(character.isspace() or not character.isprintable() for character in cleaned):
        raise ValueError(f"The renderer bearer token must be at least {_MIN_TOKEN_LENGTH} printable characters with no spaces.")
    return cleaned


def save_runtime_override(
    *,
    queue_mode: Literal["local", "remote"],
    default_backend: Literal["auto", "cairo", "opengl"] = "cairo",
    default_formulas: Literal["latex", "builtin"] | None = None,
    url: str | None = None,
    name: str | None = None,
    token: str | None = None,
    token_file: str | None = None,
) -> dict[str, Any]:
    if not local_renderer_configurable():
        raise PermissionError("Renderer settings can only be changed in local workspace mode.")
    if queue_mode not in {"local", "remote"}:
        raise ValueError("queueMode must be 'local' or 'remote'.")
    if default_backend not in {"auto", "cairo", "opengl"}:
        raise ValueError("defaultBackend must be 'auto', 'cairo' or 'opengl'.")

    existing = read_runtime_override()
    if default_formulas is None:
        default_formulas = existing.get("defaultFormulas")
    env_cfg = get_settings().render
    normalized_url: str | None = (url.strip() if url is not None else existing.get("url") or env_cfg.renderer_url or "").strip() or None
    normalized_name: str | None = (name.strip()[:60] if name is not None else existing.get("name") or env_cfg.renderer_name or "").strip() or None
    resolved_token_file: str | None = (
        token_file.strip() if token_file is not None else existing.get("tokenFile") or env_cfg.renderer_token_file or ""
    ).strip() or None

    if token is not None and token.strip():
        cleaned_token = _validate_token_string(token)
        token_path = _runtime_token_path()
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(cleaned_token + "\n", encoding="utf-8")
        if os.name != "nt":
            token_path.chmod(0o600)
        resolved_token_file = str(token_path)

    if queue_mode == "remote":
        if not normalized_url:
            raise ValueError("Remote renderer URL is required (for example http://127.0.0.1:18000 or http://100.x.y.z:8000).")
        normalized_url = validate_renderer_url(normalized_url)
        if not resolved_token_file:
            raise ValueError("Provide a renderer bearer token or token file path before switching to remote rendering.")
        read_token(Path(resolved_token_file))
    elif normalized_url:
        normalized_url = validate_renderer_url(normalized_url)

    payload = {
        "queueMode": queue_mode,
        "defaultBackend": default_backend,
        "defaultFormulas": default_formulas,
        "url": normalized_url,
        "name": normalized_name,
        "tokenFile": resolved_token_file,
    }
    config_path = _runtime_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(config_path)
    forget_status()
    return payload


def remote_queue() -> bool:
    return resolve_renderer_config().queue_mode == "remote"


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
        resolved = resolve_renderer_config()
        url = resolved.url or ""
        token_file = resolved.token_file or ""
        if not url or not token_file:
            raise RendererUnavailable("No renderer is connected yet. Rendering needs your private renderer machine; "
                                      f"editing, saving and Fast geometry still work. {DOCS_HINT}")
        try:
            base = validate_renderer_url(url)
        except ValueError as error:
            raise RendererUnavailable(str(error)) from error
        raw_name = resolved.name or ""
        name = raw_name[:60] or urlsplit(base).hostname or "renderer"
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


def test_renderer_connection(
    *,
    url: str,
    name: str | None = None,
    token: str | None = None,
    token_file: str | None = None,
) -> dict[str, Any]:
    """Probe a candidate private/Colab remote renderer without saving configuration."""
    if not local_renderer_configurable():
        raise PermissionError("Renderer testing is only available in local workspace mode.")
    base = validate_renderer_url(url)
    resolved_token: str | None = None
    if token is not None and token.strip():
        resolved_token = _validate_token_string(token)
    else:
        existing = read_runtime_override()
        env_cfg = get_settings().render
        candidate_file = (token_file or existing.get("tokenFile") or env_cfg.renderer_token_file or "").strip()
        if not candidate_file:
            raise ValueError("Provide a renderer bearer token or token file path to test the connection.")
        resolved_token = read_token(Path(candidate_file))
    label = (name or "").strip()[:60] or urlsplit(base).hostname or "renderer"
    client = RemoteRenderer(RendererConfig(url=base, name=label, token=resolved_token))
    result: dict[str, Any] = {
        "online": False,
        "available": False,
        "compatible": None,
        "name": label,
        "host": client.config.host,
        "manimCE": None,
        "sandbox": None,
        "latex": None,
        "backends": None,
        "detail": None,
    }
    try:
        identity = client.identity(timeout=5)
        from .compiler import compiler_version

        compatible = identity.get("compilerVersion") == compiler_version()
        result.update(
            online=True,
            available=compatible and bool(identity.get("manimCE")),
            compatible=compatible,
            manimCE=identity.get("manimCE"),
            sandbox=identity.get("sandbox"),
            latex=identity.get("latex"),
            backends=identity.get("backends"),
        )
        if not identity.get("manimCE"):
            result["detail"] = f'Renderer "{label}" is reachable but ManimCE is not installed there.'
        elif not compatible:
            result["detail"] = (
                f'Renderer "{label}" runs a different Manim Studio release than this editor. '
                "Sync both to the same commit so compiled scenes match."
            )
    except (RendererUnavailable, RendererRejected) as error:
        result["detail"] = str(error)
    return result


def renderer_status(*, refresh: bool = False) -> dict[str, Any]:
    """What the editor shows about rendering. Cached briefly so the editor can poll it cheaply."""
    global _status_cache
    configurable = local_renderer_configurable()
    local_caps = renderer_capabilities(refresh=refresh)
    default_backend = effective_default_backend()
    remote_cfg = _remote_config_summary() if configurable else None
    if not remote_queue():
        return {
            "mode": "local",
            "configured": True,
            "online": True,
            "available": True,
            "name": None,
            "detail": None,
            "backends": local_caps,
            "defaultBackend": default_backend,
            "defaultFormulas": effective_default_formulas(local_caps["tex"]),
            "configurable": configurable,
            "colabCliAvailable": local_caps["colabCli"],
            "remoteConfig": remote_cfg,
        }
    with _status_lock:
        now = time.monotonic()
        if not refresh and _status_cache is not None and now - _status_cache[0] < _STATUS_TTL_SECONDS:
            return _status_cache[1]
        status: dict[str, Any] = {
            "mode": "remote",
            "configured": False,
            "online": False,
            "available": False,
            "name": None,
            "host": None,
            "detail": None,
            "manimCE": None,
            "sandbox": None,
            "compatible": None,
            "backends": None,
            "latex": None,
            "defaultBackend": default_backend,
            "defaultFormulas": effective_default_formulas(None),
            "configurable": configurable,
            "colabCliAvailable": local_caps["colabCli"],
            "remoteConfig": remote_cfg,
        }
        try:
            renderer = RemoteRenderer.from_environment()
            status.update(configured=True, name=renderer.name, host=renderer.config.host)
            identity = renderer.identity()
            from .compiler import compiler_version

            compatible = identity.get("compilerVersion") == compiler_version()
            status.update(
                online=True,
                available=compatible and bool(identity.get("manimCE")),
                compatible=compatible,
                manimCE=identity.get("manimCE"),
                sandbox=identity.get("sandbox"),
                backends=identity.get("backends"),
                latex=identity.get("latex"),
                defaultFormulas=effective_default_formulas(identity.get("latex")),
            )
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
