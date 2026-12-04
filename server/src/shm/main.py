from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from shm.api.exception_handlers import register_error_handlers
from shm.api.router import api_router
from shm.core.env import load_env_settings
from shm.core.logs import configure_logging
from shm.runtime import Runtime


def create_app(runtime: Runtime | None = None) -> FastAPI:
    """Build the FastAPI application around a runtime; without one, read the environment."""
    configure_logging()
    if runtime is None:
        runtime = Runtime.create(load_env_settings())

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            await runtime.start()
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="SHM Lights", lifespan=lifespan)
    app.state.runtime = runtime
    register_error_handlers(app)
    app.include_router(api_router)
    return app
