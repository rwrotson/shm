"""CONF OFF: addressed OFF commands for disabled lamps, retried until saved as done."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from shm.core.errors import LibraryWriteError
from shm.core.mqtt_topics import zigbee_command_topic
from shm.devices.adapters import LightAdapter, Sent
from shm.services.mqtt.callbacks import LampOffKey, MqttCallbacks
from shm.services.mqtt.connection import MqttConnection

OFF_RETRY_S = 1
WAITING_FOR_BRIDGE = "Waiting for MQTT broker and Zigbee bridge"


@dataclass(frozen=True)
class _PendingOff:
    error: str
    accepted: bool = False


class LampOffQueue:
    """Publish an OFF to each newly disabled lamp and retry it every `OFF_RETRY_S`."""

    def __init__(
        self,
        adapters: dict[str, LightAdapter],
        callbacks: MqttCallbacks,
        connection: MqttConnection,
        sent: Callable[[str], Sent],
    ) -> None:
        self.adapters = adapters
        self.callbacks = callbacks
        self.connection = connection
        self._sent = sent
        self._pending: dict[LampOffKey, _PendingOff] = {}
        self._retry: asyncio.Task[None] | None = None

    @property
    def retry_task(self) -> asyncio.Task[None] | None:
        """The running retry loop, if any OFF is pending."""
        return self._retry

    def start(self, pending_off: dict[str, list[str]]) -> None:
        """Restore the OFFs that were waiting when the API stopped."""
        self._pending = {
            (zone_id, device): _PendingOff(WAITING_FOR_BRIDGE)
            for zone_id, devices in pending_off.items()
            for device in devices
        }
        self._start_retry()
        self._report_changes({})

    def clear(self) -> None:
        """Forget the pending OFFs once the retry loop has been cancelled."""
        self._retry = None
        self._pending.clear()

    def disable_lamps(self, zone_id: str, newly_disabled: list[str]) -> None:
        """Queue an addressed OFF only after the disabling change has been saved."""
        before = self._pending.copy()
        disabled = self.callbacks.state(zone_id).disabled
        for key in tuple(self._pending):
            if key[0] == zone_id and key[1] not in disabled:
                del self._pending[key]
        if newly_disabled:
            self._sent(zone_id).pop(self.adapters[zone_id].topic, None)
        for device in newly_disabled:
            key = (zone_id, device)
            self._pending[key] = _PendingOff(WAITING_FOR_BRIDGE)
            self._publish(key)
        self._start_retry()
        self._report_changes(before)

    def retry(self) -> None:
        """Retry addressed OFFs after connectivity changes or a retry interval."""
        before = self._pending.copy()
        for key in tuple(self._pending):
            self._publish(key)
        self._report_changes(before)

    def _start_retry(self) -> None:
        if self._pending and self._retry is None:
            self._retry = asyncio.create_task(self._retry_loop())

    def _publish(self, key: LampOffKey) -> None:
        zone_id, device = key
        if not self._pending[key].accepted:
            if not self.connection.connected or not self.callbacks.bridge_online():
                return
            adapter = self.adapters[zone_id]
            topic = zigbee_command_topic(device)
            payload = {"state": "OFF"}
            error = self.connection.publish(
                topic,
                payload,
                qos=adapter.qos,
                retain=adapter.retain,
            )
            if error is not None:
                self._pending[key] = _PendingOff(error)
                return
            self._sent(zone_id)[topic] = payload
        try:
            self.callbacks.off_accepted(zone_id, device)
        except LibraryWriteError as error:
            self._pending[key] = _PendingOff(str(error), accepted=True)
        else:
            del self._pending[key]

    def _report_changes(self, before: dict[LampOffKey, _PendingOff]) -> None:
        if self._pending != before:
            self.callbacks.off_errors(
                {key: attempt.error for key, attempt in self._pending.items()},
            )

    async def _retry_loop(self) -> None:
        try:
            while self._pending:
                await asyncio.sleep(OFF_RETRY_S)
                self.retry()
        finally:
            self._retry = None
