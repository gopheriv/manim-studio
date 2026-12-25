"""FastAPI application: middleware, lifespan, exception handlers, and router registration."""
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
from .config import get_settings, validate_startup_config
from .container import shutdown_services, startup_services
from .errors import register_exception_handlers
from .hosted_controls import HostedControls
from .observability.logging import configure_logging
from .observability.middleware import RequestTelemetry
from .remote_renderer import renderer_role
from .renderer_gate import RendererGate, check_renderer_configuration
from .routers import account, ai, audio, catalog, graphs, pipeline, projects, renders, session, system

logger = logging.getLogger(__name__)


def recover_work(stop: threading.Event) -> None:
    wakeup = api_support.render_manager.recovery_wakeup
    while not stop.is_set():
        observed = wakeup.checkpoint()
        try:
            pipeline.recover_interrupted_runs()
            api_support.render_manager.recover_queued(stop)
        except Exception:
            logger.exception("Could not recover interrupted work")
        wakeup.wait(observed, stop)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = validate_startup_config()
    configure_logging(log_format=settings.telemetry.log_format, log_level=settings.telemetry.log_level)
    if hosted_mode():
        public_origin()
    if renderer_role():
        check_renderer_configuration()
    startup_services()
    stop = api_support.render_manager.recovery_wakeup.stop_token()
    recovery = asyncio.create_task(asyncio.to_thread(recover_work, stop))
    try:
        yield
    finally:
        stop.set()
        await recovery
        shutdown_services()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="Manim Studio API",
        version="0.1.0",
        description="Validated graph compilation and local ManimCE rendering for Manim Studio.",
        lifespan=lifespan,
    )
    register_exception_handlers(application)
    # Inside telemetry so rejections keep a request ID, and inside CORS so browsers can read them.
    if renderer_role():  # Innermost: HostedControls checks the token first, then only the render protocol exists.
        application.add_middleware(RendererGate)
    application.add_middleware(BrowserSessions)
    application.add_middleware(HostedControls)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Next-Cursor"],
    )
    application.add_middleware(RequestTelemetry)

    for module in (system, session, account, audio, catalog, ai, pipeline, graphs, projects, renders):
        application.include_router(module.router)
    return application


app = create_app()
