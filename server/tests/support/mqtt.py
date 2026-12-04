import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any, cast
from unittest.mock import Mock

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.devices.adapters import StripAdapter, ZigbeeGroupAdapter
from shm.runtime import Runtime
from shm.services.controller import Controller
from shm.services.library import Library
from shm.services.pacing import BroadcastWindow
from shm.services.presets import PresetService
from shm.services.scheduler import Scheduler
from tests.support.setup import BRIDGE_DEVICE_LIST, group_report


class FakeMqtt:
    """A Paho client substitute with explicit broker events and recorded publishes."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        # Zigbee2MQTT group requests, kept apart so scene command assertions ignore group sync.
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.rc = mqtt.MQTT_ERR_SUCCESS
        self.client = Mock(spec=mqtt.Client, publish=self.publish)

    def factory(self) -> mqtt.Client:
        return cast("mqtt.Client", self.client)

    def publish(self, topic: str, payload: str, **_options: object) -> mqtt.MQTTMessageInfo:
        target = self.requests if "/bridge/request/" in topic else self.published
        target.append((topic, json.loads(payload)))
        result = mqtt.MQTTMessageInfo(0)
        result.rc = self.rc
        return result

    def connect(self) -> None:
        self.client.on_connect(self.client, None, None, ReasonCode(PacketTypes.CONNACK), None)

    def disconnect_event(self) -> None:
        self.client.on_disconnect(
            self.client,
            None,
            None,
            ReasonCode(PacketTypes.DISCONNECT),
            None,
        )

    def report(self, topic: str, payload: object) -> None:
        message = mqtt.MQTTMessage(topic=topic.encode())
        message.payload = json.dumps(payload).encode()
        self.client.on_message(self.client, None, message)


@pytest.fixture
def live(runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> tuple[Controller, FakeMqtt]:
    """The runtime's controller with a fake MQTT client and short adapter timings."""
    monkeypatch.setattr(ZigbeeGroupAdapter, "interval", 0.02)
    monkeypatch.setattr(ZigbeeGroupAdapter, "settle_delay", 0.05)
    monkeypatch.setattr(ZigbeeGroupAdapter, "hold", 0.1)
    monkeypatch.setattr(ZigbeeGroupAdapter, "quiet", 0.03)
    monkeypatch.setattr(StripAdapter, "interval", 0.01)
    client = FakeMqtt()
    env = runtime.env.model_copy(update={"shm_demo": False})
    controller = Controller(runtime.setup, runtime.library, env, mqtt_factory=client.factory)
    controller.transport.window = BroadcastWindow(8, 0.5)
    return controller, client


def open_library(runtime: Runtime) -> Library:
    """Reopen the library file of the runtime's temporary data directory."""
    assert runtime.env.shm_data is not None
    return Library.open(runtime.setup, runtime.env.shm_data)


def bridge_group_list(controller: Controller) -> list[dict[str, object]]:
    return [
        group_report(adapter.group, controller.zone(zone_id).devices)
        for zone_id, adapter in controller.adapters.items()
        if isinstance(adapter, ZigbeeGroupAdapter)
    ]


def run_live(
    live: tuple[Controller, FakeMqtt],
    scenario: Callable[[], Awaitable[None]],
) -> None:
    controller, client = live

    async def run() -> None:
        await controller.start()
        client.connect()
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        try:
            await scenario()
        finally:
            await controller.stop()

    asyncio.run(run())


def scheduler_for(controller: Controller) -> Scheduler:
    """A scheduler for a controller built outside the runtime."""
    return Scheduler(PresetService(controller, controller.library), controller, controller.library)


async def idle(controller: Controller) -> None:
    """Wait until every scene's sender is done."""
    await controller.transport.drain()
