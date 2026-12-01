from fastapi import FastAPI, Request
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
    """Answer domain errors with their status and `{"detail": message}`."""
    app.add_exception_handler(ShmError, _domain_error)


async def _domain_error(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ShmError):
        raise TypeError(f"Unexpected error {type(error).__name__}")
    return JSONResponse({"detail": str(error)}, status_code=status_for_error(type(error)))
