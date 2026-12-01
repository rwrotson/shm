import asyncio
import json
from types import SimpleNamespace
from typing import Any

import paho.mqtt.client as mqtt
import pytest

from app.core.errors import ServiceUnavailableError
from app.devices.adapters import StripAdapter, ZigbeeGroupAdapter
from app.devices.zones import ZonePatch
from app.runtime import Runtime
from app.services.controller import Controller
from app.services.pacing import BroadcastWindow
from tests.support.setup import ADAPTERS


def test_reports_update_zones_and_group_status(runtime: Runtime) -> None:
    controller = runtime.controller

    async def scenario() -> None:
        controller.handle_report("zigbee2mqtt/bridge/state", {"state": "online"})
        controller.handle_report(
            "zigbee2mqtt/bridge/groups",
            [{"friendly_name": "group_a", "members": [1, 2]}, "junk"],
        )
        controller.handle_report("zigbee2mqtt/group_a", {"state": "ON", "brightness": 254})
        controller.handle_report("shm/strip/strip_a/state", {"error": "bad"})
        controller.handle_report("test/strip/bravo/state", {"online": False})
        controller.handle_report("unknown/topic", {"state": "ON"})
        await asyncio.sleep(0)

    asyncio.run(scenario())
    zones = controller.zones
    assert zones["zigbee_a"].power is True
    assert zones["zigbee_a"].brightness == 100
    assert zones["zigbee_a"].online is False
    assert zones["zigbee_a"].error == "Bulbs in group: 2/5"
    assert zones["strip_a"].error == "bad"
    assert zones["strip_b"].online is False


def test_patch_needs_mqtt_outside_demo(runtime: Runtime) -> None:
    controller = runtime.controller
    controller.demo = False
    with pytest.raises(ServiceUnavailableError, match="MQTT broker is unavailable"):
        asyncio.run(controller.patch("strip_a", ZonePatch(power=True)))
    controller.mqtt_connected = True
    with pytest.raises(ServiceUnavailableError, match="Zigbee group is not ready"):
        asyncio.run(controller.patch("zigbee_a", ZonePatch(power=True)))


def test_start_in_demo_marks_every_zone_online(runtime: Runtime) -> None:
    async def scenario() -> None:
        await runtime.start()
        await runtime.stop()

    asyncio.run(scenario())
    assert all(zone.online for zone in runtime.controller.zones.values())


def test_group_state_does_not_switch_a_masked_scene(runtime: Runtime) -> None:
    controller = runtime.controller
    zone = controller.zones["zigbee_a"]
    zone.power = True
    zone.active = zone.devices[:1]

    async def scenario() -> None:
        # All members pass through OFF while lamp-by-lamp commands land.
        controller.handle_report("zigbee2mqtt/group_a", {"state": "OFF", "brightness": 127})
        await asyncio.sleep(0)

    asyncio.run(scenario())
    assert zone.power is True
    assert zone.brightness == 50


class FakeMqtt:
    """Records publishes; `rc` is what each publish returns."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.rc = mqtt.MQTT_ERR_SUCCESS

    def publish(self, topic: str, payload: str, **_options: object) -> SimpleNamespace:
        self.published.append((topic, json.loads(payload)))
        return SimpleNamespace(rc=self.rc)


@pytest.fixture
def live(runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> tuple[Controller, FakeMqtt]:
    """The runtime's controller connected to a fake MQTT client, with short adapter timings."""
    monkeypatch.setattr(ZigbeeGroupAdapter, "interval", 0.02)
    monkeypatch.setattr(ZigbeeGroupAdapter, "settle_delay", 0.05)
    monkeypatch.setattr(ZigbeeGroupAdapter, "hold", 0.1)
    monkeypatch.setattr(ZigbeeGroupAdapter, "quiet", 0.03)
    monkeypatch.setattr(StripAdapter, "interval", 0.01)
    controller = runtime.controller
    controller.window = BroadcastWindow(8, 0.5)
    client = FakeMqtt()
    controller.demo = False
    controller.mqtt_connected = True
    controller._mqtt = client  # type: ignore[assignment]
    for zone in controller.zones.values():
        zone.online = True
    return controller, client


async def idle(controller: Controller) -> None:
    """Wait until every scene's sender is done."""
    while controller._senders:
        await asyncio.gather(*controller._senders.values())


def test_drag_sends_first_change_at_once_and_last_change_last(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    group = "zigbee2mqtt/group_a/set"

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True, brightness=10))
        await asyncio.sleep(0)
        assert client.published == [
            (group, ADAPTERS["zigbee_a"].payload(controller.zones["zigbee_a"])),
        ]
        for value in range(11, 31):
            await controller.patch("zigbee_a", ZonePatch(brightness=value))
        assert len(client.published) == 1
        assert controller.zones["zigbee_a"].pending is True
        await idle(controller)

    asyncio.run(scenario())
    level = round(30 * 254 / 100)
    final, sync = client.published[1:]
    assert final[1]["command"]["payload"]["level"] == level
    assert sync == (group, {"brightness": level, "transition": 0})
    assert controller.zones["zigbee_a"].pending is False


def test_change_during_settle_goes_before_the_settle_command(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await asyncio.sleep(0)
        await controller.patch("zigbee_a", ZonePatch(brightness=20))
        while len(client.published) < 2:  # noqa: ASYNC110 - polling the fake transport
            await asyncio.sleep(0.005)
        # The sender now waits to settle; the new change goes first and the settle follows it.
        await asyncio.sleep(0.02)
        await controller.patch("zigbee_a", ZonePatch(hue=100))
        await idle(controller)

    asyncio.run(scenario())
    level, colour, sync = (payload for _, payload in client.published[1:])
    assert level["command"]["payload"]["level"] == 51
    assert colour["color"] == {"hue": 100, "saturation": 100}
    # Paced apart, the colour fades over the gap since the previous command.
    assert colour["transition"] > 0
    assert sync == {"brightness": 51, "transition": 0}


def test_reserved_broadcast_waits_for_the_fader_to_rest(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    # Power on costs 3 of 4 entries; only the reserved one is left for the drag.
    controller.window = BroadcastWindow(4, 10)

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await asyncio.sleep(0)
        for value in range(10, 20):
            await controller.patch("zigbee_a", ZonePatch(brightness=value))
            await asyncio.sleep(0.01)
        assert len(client.published) == 1
        await asyncio.sleep(0.06)
        for task in tuple(controller._senders.values()):
            task.cancel()
        await asyncio.sleep(0)

    asyncio.run(scenario())
    assert len(client.published) == 2
    final = client.published[1][1]["command"]["payload"]
    assert final["level"] == round(19 * 254 / 100)
    # The final command fades no longer than the adapter interval.
    assert final["transtime"] <= 1


def test_stale_reports_do_not_roll_back_while_commands_are_recent(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, _ = live
    zone = controller.zones["zigbee_a"]
    controller.bridge_online = True
    controller.group_members = {"group_a": 5}

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True, brightness=80))
        controller.handle_report("zigbee2mqtt/group_a", {"state": "ON", "brightness": 10})
        assert zone.brightness == 80
        await idle(controller)
        controller.handle_report("zigbee2mqtt/group_a", {"state": "ON", "brightness": 10})
        assert zone.brightness == 80
        await asyncio.sleep(0.12)
        controller.handle_report("zigbee2mqtt/group_a", {"state": "ON", "brightness": 127})
        await asyncio.sleep(0)

    asyncio.run(scenario())
    assert zone.brightness == 50


def test_reconnect_makes_the_next_command_complete(live: tuple[Controller, FakeMqtt]) -> None:
    controller, client = live
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await idle(controller)
        controller._set_connected(True)  # noqa: FBT003 - the MQTT callback
        await controller.patch("zigbee_a", ZonePatch(brightness=40))
        await idle(controller)

    asyncio.run(scenario())
    assert client.published[-1] == ("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(zone))


def test_unchanged_strip_state_ends_pending_without_a_command(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    zone = controller.zones["strip_a"]

    async def scenario() -> None:
        await controller.patch("strip_a", ZonePatch(hue=10))
        await idle(controller)
        # A strip command waits for a device state report.
        assert zone.pending is True
        await controller.patch("strip_a", ZonePatch(hue=10))
        await idle(controller)

    asyncio.run(scenario())
    assert len(client.published) == 1
    assert zone.pending is False


def test_failed_publish_reports_error_and_forgets_what_was_sent(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_a"]
    client.rc = mqtt.MQTT_ERR_NO_CONN

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await idle(controller)
        client.rc = mqtt.MQTT_ERR_SUCCESS
        await controller.patch("zigbee_a", ZonePatch(brightness=40))
        await idle(controller)

    asyncio.run(scenario())
    assert client.published[-1] == ("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(zone))
    assert zone.error is None


def test_disabled_lamp_is_switched_off_once(live: tuple[Controller, FakeMqtt]) -> None:
    controller, client = live

    async def scenario() -> None:
        await controller.patch("zigbee_b", ZonePatch(power=True))
        await idle(controller)
        await controller.patch("zigbee_b", ZonePatch(disabled=["zigbee_b_2"]))
        await idle(controller)
        await controller.patch("zigbee_b", ZonePatch(hue=5))
        await idle(controller)

    asyncio.run(scenario())
    lamp_2 = [
        payload for topic, payload in client.published if topic == "zigbee2mqtt/zigbee_b_2/set"
    ]
    assert lamp_2 == [{"state": "OFF"}]
    assert [topic for topic, _ in client.published[-2:]] == [
        "zigbee2mqtt/zigbee_b_1/set",
        "zigbee2mqtt/zigbee_b_3/set",
    ]


def test_patch_coalesces_updates_for_a_blocked_subscriber(runtime: Runtime) -> None:
    controller = runtime.controller

    async def scenario() -> None:
        slow = controller.subscribe()
        healthy = controller.subscribe()
        in_flight = slow.get_nowait()
        healthy.get_nowait()
        assert json.loads(in_flight)["zones"]["strip_a"]["power"] is False
        for hue in (90, 180, 270):
            await asyncio.wait_for(controller.patch("strip_a", ZonePatch(power=True, hue=hue)), 1)
            assert json.loads(healthy.get_nowait())["zones"]["strip_a"]["hue"] == hue

        assert json.loads(slow.get_nowait())["zones"]["strip_a"]["hue"] == 270
        assert slow.empty()

    asyncio.run(scenario())


def test_conf_off_retries_and_can_be_cancelled(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, client = live
    monkeypatch.setattr("app.services.controller.OFF_RETRY_S", 0.02)
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})

    async def scenario() -> None:
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
        assert controller.library.disabled[zone.id] == [lamp]
        assert lamp not in zone.active
        controller.handle_report("zigbee2mqtt/group_b", {"state": "OFF"})
        assert zone.error
        assert lamp in zone.error
        await controller.patch(zone.id, ZonePatch(hue=60))
        assert zone.error
        assert lamp in zone.error
        await idle(controller)
        client.rc = mqtt.MQTT_ERR_SUCCESS
        await asyncio.sleep(0.06)
        assert client.published.count(off) == 2
        assert zone.error is None

        await controller.patch(zone.id, ZonePatch(disabled=[], active=[lamp]))
        await idle(controller)
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
        client.rc = mqtt.MQTT_ERR_SUCCESS
        await controller.patch(zone.id, ZonePatch(disabled=[], active=[lamp]))
        await idle(controller)
        await asyncio.sleep(0.06)
        assert client.published.count(off) == 3
        assert zone.active == [lamp]
        assert zone.error is None

    asyncio.run(scenario())


def test_disabling_mid_drag_excludes_group_and_lamp_from_settle(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    group = "zigbee2mqtt/group_a/set"
    lamp = "zigbee_a_1"
    lamp_topic = f"zigbee2mqtt/{lamp}/set"

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await idle(controller)
        await controller.patch("zigbee_a", ZonePatch(brightness=20))
        while len(client.published) < 2:  # noqa: ASYNC110 - polling the fake transport
            await asyncio.sleep(0.005)
        await controller.patch("zigbee_a", ZonePatch(disabled=[lamp]))
        await controller.patch("zigbee_a", ZonePatch(brightness=30))
        await idle(controller)

    asyncio.run(scenario())
    assert client.published[1][0] == group
    assert group not in [topic for topic, _ in client.published[2:]]
    assert [payload for topic, payload in client.published if topic == lamp_topic] == [
        {"state": "OFF"},
    ]
    assert client.published[-1][1] == {"brightness": 76, "transition": 0}
