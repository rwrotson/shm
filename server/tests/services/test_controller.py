import asyncio

import pytest

from app.core.errors import ServiceUnavailableError
from app.devices.zones import ZonePatch
from app.runtime import Runtime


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
