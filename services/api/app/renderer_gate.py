"""The private renderer's front door (MANIM_STUDIO_ROLE=renderer).

A renderer answers only the editor's render protocol. HostedControls already demands the bearer token on every route
except the health checks; this gate refuses to start without a strong token and returns 404 for every other route, so
projects, AI, accounts and the editor UI do not exist on the renderer.
"""
from __future__ import annotations

import json
import re

from starlette.types import ASGIApp, Receive, Scope, Send

from .account_context import hosted_mode
from .config import get_settings

_ID = r"[A-Za-z0-9-]{1,64}"
_ALLOWED: tuple[tuple[str, re.Pattern[str]], ...] = tuple((method, re.compile(pattern)) for method, pattern in (
    ("GET", r"/api/(health|ready)"),
    ("GET", r"/api/renderer/identity"),
    ("POST", r"/api/renders"),
    ("GET", rf"/api/renders/{_ID}"),
    ("DELETE", rf"/api/renders/{_ID}"),
    ("GET", rf"/api/renders/{_ID}/(logs|manifest|artifacts)"),
    ("POST", rf"/api/renders/{_ID}/cancel"),
    ("POST", r"/api/graphs/preview-frame"),
))
MIN_TOKEN_LENGTH = 32


def check_renderer_configuration() -> None:
    token = get_settings().hosted.api_token
    if len(token) < MIN_TOKEN_LENGTH:
        raise RuntimeError(f"A renderer needs MANIM_STUDIO_API_TOKEN of at least {MIN_TOKEN_LENGTH} characters.")
    if hosted_mode():
        raise RuntimeError("Run the renderer with MANIM_STUDIO_ACCESS_MODE=local: it has no accounts.")


def renderer_route_allowed(method: str, path: str) -> bool:
    if method == "HEAD":
        method = "GET"
    return any(method == allowed and pattern.fullmatch(path) for allowed, pattern in _ALLOWED)


class RendererGate:
    def __init__(self, app: ASGIApp) -> None:
        check_renderer_configuration()
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http" or not renderer_route_allowed(scope.get("method", "GET"), scope.get("path", "")):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            body = json.dumps({"detail": "Not found"}).encode()
            await send({"type": "http.response.start", "status": 404, "headers": [
                (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)
