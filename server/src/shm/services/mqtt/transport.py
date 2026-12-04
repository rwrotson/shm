"""The controller's view of MQTT: broker connection, scene senders and CONF OFF retries."""

import asyncio
from typing import Any

from shm.core.env import EnvSettings
from shm.core.mqtt_topics import BRIDGE_TOPICS, GROUP_RESPONSES
from shm.devices.adapters import LightAdapter, Sent, ZigbeeGroupAdapter
from shm.services.mqtt.callbacks import MqttCallbacks
from shm.services.mqtt.connection import MqttConnection, MqttFactory
from shm.services.mqtt.lamp_off import LampOffQueue
from shm.services.mqtt.scene_sender import SceneSend, SceneSender
from shm.services.pacing import BroadcastWindow


class MqttTransport:
    """Hand off broker events and send scene commands in device order and at device pace."""

    def __init__(
        self,
        env: EnvSettings,
        adapters: dict[str, LightAdapter],
        callbacks: MqttCallbacks,
        client_factory: MqttFactory,
        window: BroadcastWindow | None = None,
    ) -> None:
        self.adapters = adapters
        self.callbacks = callbacks
        topics = [
            topic
            for adapter in adapters.values()
            for topic in (adapter.state_topic, *adapter.part_state_topics)
        ]
        self.connection = MqttConnection(
            env,
            [*topics, *BRIDGE_TOPICS, GROUP_RESPONSES],
            client_factory,
        )
        # Shared by every scene; senders read it through `self` so it may be replaced.
        self.window = window or BroadcastWindow(
            ZigbeeGroupAdapter.broadcast_limit,
            ZigbeeGroupAdapter.broadcast_lifetime,
        )
        self._senders = {
            zone_id: SceneSender(zone_id, adapter, callbacks, self.connection, self)
            for zone_id, adapter in adapters.items()
        }
        self.lamp_off = LampOffQueue(adapters, callbacks, self.connection, self._sent)

    def _sent(self, zone_id: str) -> Sent:
        return self._senders[zone_id].sent

    def start(self, pending_off: dict[str, list[str]]) -> None:
        """Restore waiting OFFs, register callbacks and start Paho's network thread."""
        self.lamp_off.start(pending_off)
        self.connection.start(connection=self._set_connected, report=self.callbacks.report)

    async def stop(self) -> None:
        """Stop accepting events, finish cancelling senders, then join Paho's thread."""
        self.connection.stop_events()
        running = [sender for sender in self._senders.values() if sender.running]
        for sender in running:
            sender.finish("MQTT transport stopped")
        tasks = [sender.task for sender in running if sender.task is not None]
        if self.lamp_off.retry_task:
            tasks.append(self.lamp_off.retry_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for sender in self._senders.values():
            sender.task = None
        self.lamp_off.clear()
        await self.connection.disconnect()

    def _set_connected(self, connected: bool) -> None:
        # The devices may have changed meanwhile: the next command of every scene is complete.
        for sender in self._senders.values():
            sender.invalidate()
        self.callbacks.connection(connected)
        if connected:
            self.retry_pending_off()

    def request(self, topic: str, payload: dict[str, Any]) -> str | None:
        """Publish a Zigbee2MQTT bridge request; return the error, or None when accepted."""
        return self.connection.publish(topic, payload, qos=1, retain=False)

    def held(self, zone_id: str) -> bool:
        """Whether the scene's commands are on their way, so its reports may be stale."""
        return self._senders[zone_id].held()

    def invalidate_sent(self, zone_id: str) -> None:
        """Forget what was sent so the scene's next command is complete."""
        self._senders[zone_id].invalidate()

    def bridge_offline(self) -> None:
        """Forget Zigbee sends and discard queued scene commands from the previous session."""
        for sender in self._senders.values():
            if isinstance(sender.adapter, ZigbeeGroupAdapter):
                sender.cancel(
                    "Zigbee bridge is unavailable"
                    if self.connection.connected
                    else "MQTT broker is unavailable",
                )

    def scene_send(self, zone_id: str) -> SceneSend | None:
        """Return the latest queued revision's main send status."""
        sender = self._senders.get(zone_id)
        return sender.outcome if sender is not None else None

    def changed(self, zone_id: str) -> None:
        """Send the scene's latest state, or wake its existing sender."""
        self._senders[zone_id].changed()

    def disable_lamps(self, zone_id: str, newly_disabled: list[str]) -> None:
        """Queue an addressed OFF only after the disabling change has been saved."""
        self.lamp_off.disable_lamps(zone_id, newly_disabled)

    def retry_pending_off(self) -> None:
        """Retry addressed OFFs after connectivity changes or a retry interval."""
        self.lamp_off.retry()

    def sender_task(self, zone_id: str) -> asyncio.Task[None] | None:
        """The scene's running sender task, if any."""
        return self._senders[zone_id].task

    def busy(self) -> bool:
        """Whether any scene's sender runs."""
        return any(sender.running for sender in self._senders.values())

    async def drain(self) -> None:
        """Wait until every scene's sender is done."""
        while self.busy():
            await asyncio.gather(
                *(sender.task for sender in self._senders.values() if sender.task is not None),
            )
