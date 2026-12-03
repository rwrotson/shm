"""Notifications the MQTT transport exchanges with the controller on the asyncio event loop."""

from collections.abc import Callable
from dataclasses import dataclass

from shm.devices.zones import ZoneState

type LampOffKey = tuple[str, str]
type LampOffErrors = dict[LampOffKey, str]


@dataclass(frozen=True)
class MqttCallbacks:
    """Scene state and notifications exchanged on the asyncio event loop."""

    state: Callable[[str], ZoneState]
    report: Callable[[str, object], None]
    connection: Callable[[bool], None]
    bridge_online: Callable[[], bool]
    send_done: Callable[[str, str | None], None]
    send_succeeded: Callable[[str], None]
    off_errors: Callable[[LampOffErrors], None]
    off_accepted: Callable[[str, str], None]
