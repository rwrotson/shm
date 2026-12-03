import asyncio
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from shm.api.deps import get_socket_runtime
from shm.runtime import Runtime

router = APIRouter()

SEND_TIMEOUT_S = 5
# A quiet socket gets a ping this long after its last frame, so a panel can detect a dead link.
HEARTBEAT_S = 15
PING_FRAME = '{"type":"ping"}'


async def _next_frame(mailbox: asyncio.Queue[str]) -> str | None:
    """Return the next state frame, or None once the socket has been quiet for a heartbeat."""
    try:
        async with asyncio.timeout(HEARTBEAT_S):
            return await mailbox.get()
    except TimeoutError:
        # A cancelled get() leaves any queued state in the mailbox for the next round.
        return None


async def _send_states(websocket: WebSocket, mailbox: asyncio.Queue[str]) -> None:
    # Pings bypass the mailbox, so they never replace a pending state; one is sent only when no
    # state is waiting.
    while True:
        frame = await _next_frame(mailbox)
        try:
            async with asyncio.timeout(SEND_TIMEOUT_S):
                await websocket.send_text(PING_FRAME if frame is None else frame)
        finally:
            if frame is not None:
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
    timed_out = False
    try:
        done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    except TimeoutError:
        timed_out = True
    finally:
        controller.unsubscribe(mailbox)
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)

    if timed_out:
        # The transport may already be gone or still blocked.
        with suppress(TimeoutError, RuntimeError, OSError):
            async with asyncio.timeout(1):
                await websocket.close(code=1013)
