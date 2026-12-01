from typing import Annotated, Any, cast

from fastapi import Depends, Header, HTTPException, Request, WebSocket

from shm.runtime import Runtime
from shm.services.controller import Controller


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


ControllerDep = Annotated[Controller, Depends(get_controller)]

INSTANCE_HEADER = "X-SHM-Instance-ID"
MUTATION_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {
        "description": "API instance changed",
        "headers": {INSTANCE_HEADER: {"schema": {"type": "string"}}},
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["detail"],
                    "properties": {"detail": {"type": "string"}},
                },
            },
        },
    },
}


async def get_mutation_controller(
    controller: ControllerDep,
    instance_id: Annotated[str | None, Header(alias=INSTANCE_HEADER)] = None,
) -> Controller:
    """Reject writes addressed to a different API instance."""
    if instance_id is not None and instance_id != controller.instance_id:
        raise HTTPException(
            status_code=409,
            detail="The light server restarted. Try again after the panel resyncs.",
            headers={INSTANCE_HEADER: controller.instance_id},
        )
    return controller


MutationControllerDep = Annotated[Controller, Depends(get_mutation_controller)]
