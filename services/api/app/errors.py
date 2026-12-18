"""Domain error hierarchy and centralized FastAPI exception handlers."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .observability.logging import bind_request_id, current_request_id
from .observability.middleware import SECURITY_HEADERS_STR

logger = logging.getLogger(__name__)


class AppError(HTTPException):
    """Base domain exception mapped to a consistent HTTP JSON response.

    Subclasses ``fastapi.HTTPException`` so domain modules never need to import
    FastAPI directly while existing callers and tests expecting ``HTTPException``
    remain 100% compatible.
    """

    default_status_code: int = 500

    def __init__(
        self,
        detail: Any,
        *,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            status_code=self.default_status_code if status_code is None else status_code,
            detail=detail,
            headers=headers,
        )


class BadRequestError(AppError):
    default_status_code = 400


class UnauthorizedError(AppError):
    default_status_code = 401


class ForbiddenError(AppError):
    default_status_code = 403


class NotFoundError(AppError):
    default_status_code = 404


class ConflictError(AppError):
    default_status_code = 409


class ValidationFailedError(AppError):
    default_status_code = 422


class QuotaExceededError(AppError):
    default_status_code = 429


class ServiceUnavailableError(AppError):
    default_status_code = 503


class GatewayTimeoutError(AppError):
    default_status_code = 504


def register_exception_handlers(app: FastAPI) -> None:
    """Register structured JSON exception handlers preserving existing `detail` response contracts."""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, error: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            content={"detail": error.detail},
            headers=error.headers,
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_error(request: Request, error: Exception) -> JSONResponse:
        request_id = current_request_id() or getattr(request.state, "request_id", None)
        with bind_request_id(request_id):
            logger.exception("Unhandled application error (request_id=%s)", request_id)
        headers = dict(SECURITY_HEADERS_STR)
        if request_id:
            headers["X-Request-ID"] = request_id
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
            headers=headers,
        )
