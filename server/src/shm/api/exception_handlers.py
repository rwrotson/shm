from math import isfinite

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from shm.core.errors import (
    IdempotencyConflictError,
    InvalidInputError,
    LibraryWriteError,
    NotFoundError,
    ServiceUnavailableError,
    ShmError,
)

ERROR_STATUS: dict[type[ShmError], int] = {
    IdempotencyConflictError: 409,
    NotFoundError: 404,
    InvalidInputError: 422,
    ServiceUnavailableError: 503,
    LibraryWriteError: 500,
}


def status_for_error(kind: type[ShmError]) -> int:
    """Return the HTTP status of a domain error."""
    for base, status in ERROR_STATUS.items():
        if issubclass(kind, base):
            return status
    raise ValueError(f"No HTTP status for {kind.__name__}")


def register_error_handlers(app: FastAPI) -> None:
    """Register responses for domain and request validation errors."""
    app.add_exception_handler(ShmError, _domain_error)
    app.add_exception_handler(RequestValidationError, _request_validation_error)


async def _domain_error(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ShmError):
        raise TypeError(f"Unexpected error {type(error).__name__}")
    return JSONResponse({"detail": str(error)}, status_code=status_for_error(type(error)))


async def _request_validation_error(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise TypeError(f"Unexpected error {type(error).__name__}")
    # A JSON number such as 1e400 decodes to infinity, which cannot be echoed as JSON.
    detail = jsonable_encoder(
        error.errors(),
        custom_encoder={float: lambda value: value if isfinite(value) else str(value)},
    )
    return JSONResponse({"detail": detail}, status_code=422)
