from typing import Annotated, cast

from fastapi import Depends, Request, WebSocket

from app.core.config import Setup
from app.runtime import Runtime
from app.services.controller import Controller


def get_runtime(request: Request) -> Runtime:
    """Return the application runtime of the request."""
    return cast(Runtime, request.app.state.runtime)


def get_socket_runtime(websocket: WebSocket) -> Runtime:
    """Return the application runtime of a WebSocket connection."""
    return cast(Runtime, websocket.app.state.runtime)


RuntimeDep = Annotated[Runtime, Depends(get_runtime)]


def get_controller(runtime: RuntimeDep) -> Controller:
    """Provide the scene controller."""
    return runtime.controller


def get_setup(runtime: RuntimeDep) -> Setup:
    """Provide the home setup."""
    return runtime.setup


ControllerDep = Annotated[Controller, Depends(get_controller)]
SetupDep = Annotated[Setup, Depends(get_setup)]
