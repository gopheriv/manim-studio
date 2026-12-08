"""FastAPI application: middleware, lifespan and router registration."""
from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import api_support
from .account_context import hosted_mode
from .api_support import animation_engine, render_manager  # noqa: F401  (re-exported for scripts and tests)
from .browser_sessions import BrowserSessions, public_origin
from .hosted_controls import HostedControls
from .remote_renderer import renderer_role
from .renderer_gate import RendererGate, check_renderer_configuration
from .routers import account, ai, catalog, graphs, pipeline, projects, renders, session, system
from .telemetry import RequestTelemetry

logger = logging.getLogger(__name__)


def recover_work(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            pipeline.recover_interrupted_runs()
            api_support.render_manager.recover_queued(stop)
        except Exception:
            logger.exception("Could not recover interrupted work")
        stop.wait(1)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if hosted_mode():
        public_origin()
    if renderer_role():
        check_renderer_configuration()
    stop = threading.Event()
    recovery = asyncio.create_task(asyncio.to_thread(recover_work, stop))
    try:
        yield
    finally:
        stop.set()
        await recovery


app = FastAPI(
    title="Manim Studio API",
    version="0.1.0",
    description="Validated graph compilation and local ManimCE rendering for Manim Studio.",
    lifespan=lifespan,
)
# Inside telemetry so rejections keep a request ID, and inside CORS so browsers can read them.
if renderer_role():  # Innermost: HostedControls checks the token first, then only the render protocol exists.
    app.add_middleware(RendererGate)
app.add_middleware(BrowserSessions)
app.add_middleware(HostedControls)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RequestTelemetry)

for module in (system, session, account, catalog, ai, pipeline, graphs, projects, renders):
    app.include_router(module.router)
