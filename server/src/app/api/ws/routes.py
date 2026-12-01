import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.api.deps import get_socket_runtime
from app.runtime import Runtime

router = APIRouter()

SEND_TIMEOUT_S = 5


async def _send_states(websocket: WebSocket, mailbox: asyncio.Queue[str]) -> None:
    while True:
        frame = await mailbox.get()
        try:
            async with asyncio.timeout(SEND_TIMEOUT_S):
                await websocket.send_text(frame)
        finally:
            mailbox.task_done()


async def _receive_until_disconnect(websocket: WebSocket) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/ws")
async def websocket_state(
    websocket: WebSocket,
    runtime: Annotated[Runtime, Depends(get_socket_runtime)],
) -> None:
    """Send the current state and subsequent updates until the panel disconnects."""
    controller = runtime.controller
    await websocket.accept()
    mailbox = controller.subscribe()
    sender = asyncio.create_task(_send_states(websocket, mailbox))
    receiver = asyncio.create_task(_receive_until_disconnect(websocket))
    try:
        done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    except TimeoutError:
        await websocket.close(code=1013)
    finally:
        controller.unsubscribe(mailbox)
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)
