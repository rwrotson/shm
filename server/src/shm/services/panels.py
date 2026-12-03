import asyncio
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4


class PanelHub:
    """State messages for HTTP and the latest-frame mailboxes of WebSocket panels."""

    def __init__(self, body: Callable[[], dict[str, Any]]) -> None:
        """`body` returns the message's `zones`, `library` and `mqtt_connected`."""
        self.instance_id = uuid4().hex
        self.sequence = 0
        self._body = body
        self._clients: set[asyncio.Queue[str]] = set()

    def message(self) -> dict[str, Any]:
        """Return the state message of `GET /api/state` and the WebSocket."""
        body = self._body()
        return {
            "zones": body.pop("zones"),
            "sync": {"instance_id": self.instance_id, "sequence": self.sequence},
            **body,
        }

    def _state_frame(self) -> str:
        return json.dumps(
            {"type": "state", **self.message()},
            ensure_ascii=False,
            separators=(",", ":"),
        )

    def subscribe(self) -> asyncio.Queue[str]:
        """Register a panel and queue the current state."""
        mailbox: asyncio.Queue[str] = asyncio.Queue(maxsize=1)
        mailbox.put_nowait(self._state_frame())
        self._clients.add(mailbox)
        return mailbox

    def unsubscribe(self, mailbox: asyncio.Queue[str]) -> None:
        """Remove a panel's queue."""
        self._clients.discard(mailbox)

    def broadcast(self) -> None:
        """Queue the latest state for each panel without waiting for the network."""
        self.sequence += 1
        if not self._clients:
            return
        frame = self._state_frame()
        for mailbox in self._clients:
            if mailbox.full():
                mailbox.get_nowait()
                mailbox.task_done()
            mailbox.put_nowait(frame)
