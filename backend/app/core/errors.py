"""Domain errors and their HTTP mapping."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError

log = logging.getLogger(__name__)


class DomainError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class NotFound(DomainError):
    """Also used for "exists but not yours", so existence across tenants isn't revealed."""

    status_code = 404
    code = "not_found"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class Conflict(DomainError):
    status_code = 409
    code = "conflict"


class PayloadTooLarge(DomainError):
    status_code = 413
    code = "payload_too_large"


class UnsupportedMediaType(DomainError):
    status_code = 415
    code = "unsupported_media_type"


class Unprocessable(DomainError):
    """Well-formed request that breaks a domain rule (e.g. an unknown jurisdiction)."""

    status_code = 422
    code = "unprocessable"


class Unauthenticated(DomainError):
    status_code = 401
    code = "unauthenticated"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        headers = None
        if isinstance(exc, Unauthenticated):
            headers = {"WWW-Authenticate": "Bearer"}
        elif exc.status_code == 503:
            headers = {"Retry-After": "60"}
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    **({"details": exc.details} if exc.details else {}),
                }
            },
            headers=headers,
        )

    async def _database_down(_: Request, exc: Exception) -> JSONResponse:
        log.error("database unavailable: %s", type(exc).__name__)
        error = {"code": "unavailable", "message": "The database isn't answering; try again later"}
        return JSONResponse(
            status_code=503, content={"error": error}, headers={"Retry-After": "60"}
        )

    for kind in (OperationalError, InterfaceError, ConnectionRefusedError):
        app.add_exception_handler(kind, _database_down)
