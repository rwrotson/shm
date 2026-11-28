from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.api.deps import get_socket_runtime
from app.runtime import Runtime

router = APIRouter()


@router.websocket("/ws")
async def websocket_state(
    websocket: WebSocket,
    runtime: Annotated[Runtime, Depends(get_socket_runtime)],
) -> None:
    """Send the state message now and after every change until the panel disconnects."""
    controller = runtime.controller
    await websocket.accept()
    controller.subscribe(websocket)
    await websocket.send_json({"type": "state", **controller.message()})
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        controller.unsubscribe(websocket)
