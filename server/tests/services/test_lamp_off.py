import asyncio
import os
from unittest.mock import DEFAULT, patch

import paho.mqtt.client as mqtt
import pytest

from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.controller import Controller
from shm.services.mqtt import lamp_off
from tests.support.mqtt import FakeMqtt, bridge_group_list, idle, open_library, run_live
from tests.support.parts import zone_patch
from tests.support.setup import BRIDGE_DEVICE_LIST


def test_disabled_lamp_is_switched_off_once(live: tuple[Controller, FakeMqtt]) -> None:
    controller, client = live

    async def scenario() -> None:
        await controller.patch("zigbee_b", zone_patch(power=True))
        await idle(controller)
        await controller.patch("zigbee_b", zone_patch(disabled=["zigbee_b_2"]))
        await idle(controller)
        assert controller.zone("zigbee_b").online
        await controller.patch("zigbee_b", zone_patch(hue=5))
        await idle(controller)

    run_live(live, scenario)
    lamp_2 = [
        payload for topic, payload in client.published if topic == "zigbee2mqtt/zigbee_b_2/set"
    ]
    assert lamp_2 == [{"state": "OFF"}]
    assert [topic for topic, _ in client.published[-2:]] == [
        "zigbee2mqtt/zigbee_b_1/set",
        "zigbee2mqtt/zigbee_b_3/set",
    ]


def test_conf_off_retries_and_can_be_cancelled(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, client = live
    monkeypatch.setattr("shm.services.mqtt.lamp_off.OFF_RETRY_S", 0.02)
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})

    async def scenario() -> None:
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, zone_patch(disabled=[lamp]))
        assert controller.library.disabled[zone.id] == [lamp]
        assert lamp not in zone.active
        controller.handle_report("zigbee2mqtt/zigbee_b", {"state": "OFF"})
        assert zone.error
        assert lamp in zone.error
        await controller.patch(zone.id, zone_patch(hue=60))
        assert zone.error
        assert lamp in zone.error
        await idle(controller)
        client.rc = mqtt.MQTT_ERR_SUCCESS
        await asyncio.sleep(0.06)
        assert client.published.count(off) == 2
        assert zone.error == mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)
        await controller.patch(zone.id, zone_patch(hue=60))
        await idle(controller)
        assert zone.error is None

        await controller.patch(zone.id, zone_patch(disabled=[], active=[lamp]))
        await idle(controller)
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, zone_patch(disabled=[lamp]))
        client.rc = mqtt.MQTT_ERR_SUCCESS
        await controller.patch(zone.id, zone_patch(disabled=[], active=[lamp]))
        await idle(controller)
        await asyncio.sleep(0.06)
        assert client.published.count(off) == 3
        assert zone.active == [lamp]
        assert zone.error is None

    run_live(live, scenario)


@pytest.mark.parametrize("new_brightness", [None, 30], ids=["carry-level", "newer-level"])
def test_disabling_mid_drag_excludes_group_and_lamp_from_settle(
    live: tuple[Controller, FakeMqtt],
    new_brightness: int | None,
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_a"]
    group = "zigbee2mqtt/group_a/set"
    lamp, *kept = zone.devices
    lamp_topic = f"zigbee2mqtt/{lamp}/set"

    async def scenario() -> None:
        await controller.patch("zigbee_a", zone_patch(power=True))
        await idle(controller)
        await controller.patch("zigbee_a", zone_patch(brightness=20))
        while len(client.published) < 2:  # noqa: ASYNC110 - polling the fake transport
            await asyncio.sleep(0.005)
        await controller.patch("zigbee_a", zone_patch(disabled=[lamp]))
        if new_brightness is not None:
            await controller.patch("zigbee_a", zone_patch(brightness=new_brightness))
        await idle(controller)

    run_live(live, scenario)
    assert client.published[1][0] == group
    assert group not in [topic for topic, _ in client.published[2:]]
    assert [payload for topic, payload in client.published if topic == lamp_topic] == [
        {"state": "OFF"},
    ]
    level = 51 if new_brightness is None else 76
    assert [
        (topic, payload) for topic, payload in client.published[2:] if "brightness" in payload
    ] == [(f"zigbee2mqtt/{device}/set", {"brightness": level, "transition": 0}) for device in kept]


def test_reconnect_retries_pending_off_when_bridge_reports_online(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})

    async def scenario() -> None:
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, zone_patch(disabled=[lamp]))
        await idle(controller)
        assert client.published.count(off) == 1
        assert zone.error
        client.disconnect_event()
        await asyncio.sleep(0)
        assert not controller.mqtt_connected

        client.rc = mqtt.MQTT_ERR_SUCCESS
        client.connect()
        await asyncio.sleep(0)
        assert controller.mqtt_connected
        assert client.published.count(off) == 1
        assert zone.errors.conf_off is not None

        client.report(BRIDGE_STATE, {"state": "online"})
        await asyncio.sleep(0)
        assert not zone.online
        assert client.published.count(off) == 2
        assert zone.error == mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)

        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        await controller.patch(zone.id, zone_patch(power=True))
        await idle(controller)
        assert zone.error is None

    run_live(live, scenario)


@pytest.mark.parametrize("cancel", [False, True], ids=["retry", "re-enable"])
def test_pending_off_after_api_restart(
    live: tuple[Controller, FakeMqtt],
    runtime: Runtime,
    monkeypatch: pytest.MonkeyPatch,
    cancel: bool,
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})
    monkeypatch.setattr(lamp_off, "OFF_RETRY_S", 0.02)

    async def disable() -> None:
        controller.handle_report(BRIDGE_GROUPS, [])
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, zone_patch(disabled=[lamp]))
        assert client.published == [off]
        assert zone.errors.conf_off == f"CONF OFF {lamp}: {mqtt.error_string(client.rc)}"
        assert open_library(runtime).pending_off == {zone.id: [lamp]}
        if cancel:
            await controller.patch(zone.id, zone_patch(disabled=[]))
            assert zone.errors.conf_off is None
            assert client.published == [off]

    run_live(live, disable)

    async def restart() -> None:
        reopened = open_library(runtime)
        broker = FakeMqtt()
        env = runtime.env.model_copy(update={"shm_demo": False})
        restarted = Runtime(env, runtime.setup, reopened, mqtt_factory=broker.factory)
        app = create_app(restarted)
        async with app.router.lifespan_context(app):
            restored_zone = restarted.controller.zone(zone.id)
            assert restored_zone.disabled == ([] if cancel else [lamp])
            assert (restored_zone.errors.conf_off is None) == cancel
            broker.connect()
            broker.report(BRIDGE_STATE, {"state": "offline"})
            broker.report(BRIDGE_GROUPS, [])
            broker.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
            await asyncio.sleep(0.06)
            assert restarted.controller.mqtt_connected
            assert broker.published == []

            broker.report(BRIDGE_STATE, {"state": "online"})
            await asyncio.sleep(0)
            assert not restored_zone.online
            assert restored_zone.error == "Zigbee group is missing"
            assert broker.published == ([] if cancel else [off])
            assert open_library(runtime).pending_off == {}
            await asyncio.sleep(0.06)
            assert broker.published == ([] if cancel else [off])

    asyncio.run(restart())


def test_conf_retries_failed_off_cleanup_without_resending(
    live: tuple[Controller, FakeMqtt],
    runtime: Runtime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})
    monkeypatch.setattr(lamp_off, "OFF_RETRY_S", 0.02)

    async def scenario() -> None:
        controller.handle_report(BRIDGE_GROUPS, [])
        with patch(
            "shm.core.files.os.replace",
            wraps=os.replace,
            side_effect=[DEFAULT, OSError("disk unavailable")],
        ):
            await controller.patch(zone.id, zone_patch(disabled=[lamp]))
        assert client.published == [off]
        assert zone.errors.conf_off == f"CONF OFF {lamp}: Could not save the scene library"
        assert open_library(runtime).pending_off == {zone.id: [lamp]}

        await asyncio.sleep(0.06)
        assert client.published == [off]
        assert zone.errors.conf_off is None
        reopened = open_library(runtime)
        assert reopened.disabled == {zone.id: [lamp]}
        assert reopened.pending_off == {}

    run_live(live, scenario)
