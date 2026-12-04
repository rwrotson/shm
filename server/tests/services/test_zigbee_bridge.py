import asyncio
from unittest.mock import Mock

import pytest

from shm.core.config import parse_setup
from shm.core.errors import ServiceUnavailableError
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.devices.zones import initial_zones
from shm.services.controller import Controller
from shm.services.mqtt import scene_sender
from shm.services.zigbee_bridge import (
    BridgeDevice,
    ZigbeeBridge,
    read_device_names,
    read_devices,
)
from tests.support.mqtt import FakeMqtt, bridge_group_list, idle, run_live
from tests.support.parts import zone_patch
from tests.support.setup import ADAPTERS, BRIDGE_DEVICE_LIST, group_report


@pytest.mark.parametrize("first_topic", [BRIDGE_GROUPS, BRIDGE_DEVICES])
def test_reconnect_requires_both_bridge_lists(
    live: tuple[Controller, FakeMqtt],
    first_topic: str,
) -> None:
    controller, client = live
    zone = controller.zone("zigbee_a")
    reports = {
        BRIDGE_GROUPS: bridge_group_list(controller),
        BRIDGE_DEVICES: BRIDGE_DEVICE_LIST,
    }

    async def scenario() -> None:
        assert zone.online
        client.disconnect_event()
        client.connect()
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(first_topic, reports[first_topic])
        client.report("zigbee2mqtt/group_a", {"state": "OFF"})
        await asyncio.sleep(0)
        assert controller.mqtt_connected
        assert not zone.online
        with pytest.raises(ServiceUnavailableError, match="Zigbee group is not ready"):
            await controller.patch(zone.id, zone_patch(power=True))

        second_topic = next(topic for topic in reports if topic != first_topic)
        client.report(second_topic, reports[second_topic])
        await asyncio.sleep(0)
        assert zone.online

    run_live(live, scenario)


@pytest.mark.parametrize("first_topic", [BRIDGE_GROUPS, BRIDGE_DEVICES])
def test_bridge_restart_requires_fresh_lists_and_only_invalidates_zigbee_commands(
    live: tuple[Controller, FakeMqtt],
    first_topic: str,
) -> None:
    controller, client = live
    zone = controller.zone("zigbee_a")
    strip = controller.zone("strip_a")
    reports = {
        BRIDGE_GROUPS: bridge_group_list(controller),
        BRIDGE_DEVICES: BRIDGE_DEVICE_LIST,
    }
    change = zone_patch(power=True, brightness=80, hue=30)

    async def scenario() -> None:
        await controller.patch(zone.id, change)
        await controller.patch(strip.id, change)
        await idle(controller)
        initial = client.published.copy()
        assert len(initial) == 2

        client.report(BRIDGE_STATE, {"state": "offline"})
        await asyncio.sleep(0)
        assert controller.mqtt_connected
        assert not zone.online

        client.report(BRIDGE_STATE, {"state": "online"})
        await asyncio.sleep(0)
        assert not zone.online

        client.report(first_topic, reports[first_topic])
        await asyncio.sleep(0)
        assert not zone.online
        with pytest.raises(ServiceUnavailableError, match="Zigbee group is not ready"):
            await controller.patch(zone.id, change)

        second_topic = next(topic for topic in reports if topic != first_topic)
        client.report(second_topic, reports[second_topic])
        await asyncio.sleep(0)
        assert zone.online
        assert client.published == initial

        await controller.patch(zone.id, change)
        await controller.patch(strip.id, change)
        await idle(controller)
        adapter = ADAPTERS[zone.id]
        assert client.published == [*initial, (adapter.topic, adapter.payload(zone))]

    run_live(live, scenario)


def test_fast_bridge_restart_discards_queued_zigbee_change(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    zone = controller.zone("zigbee_a")

    async def scenario() -> None:
        client.report(BRIDGE_STATE, {"state": "offline"})
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await controller.patch(zone.id, zone_patch(power=True))
        await asyncio.sleep(0)
        await idle(controller)
        assert zone.online
        assert not zone.pending
        assert not client.published

    run_live(live, scenario)


def test_fast_broker_reconnect_discards_waiting_zigbee_command(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, client = live
    zone = controller.zone("zigbee_a")
    adapter = controller.adapters[zone.id]
    window = controller.transport.window
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(scene_sender, "time", Mock(monotonic=clock))

    async def scenario() -> None:
        await controller.patch(zone.id, zone_patch(power=False))
        await idle(controller)
        initial = [(adapter.topic, {"state": "OFF"})]
        assert client.published == initial
        free = window.free(clock.return_value)

        await controller.patch(zone.id, zone_patch(power=True))
        await asyncio.sleep(0)
        assert zone.pending
        assert client.published == initial
        sender = controller.transport.sender_task(zone.id)
        assert sender is not None

        client.disconnect_event()
        client.connect()
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        assert zone.online
        assert window.free(clock.return_value) == free

        clock.return_value = window.lifetime
        async with asyncio.timeout(1):
            await asyncio.gather(sender, return_exceptions=True)
        assert client.published == initial
        assert not zone.pending

        await controller.patch(zone.id, zone_patch(power=True, brightness=40))
        await idle(controller)
        assert client.published == [*initial, (adapter.topic, adapter.payload(zone))]

    run_live(live, scenario)


@pytest.mark.parametrize("member", ["unrelated", "unknown", "extra", "duplicate"])
def test_group_readiness_checks_each_member(live: tuple[Controller, FakeMqtt], member: str) -> None:
    controller, client = live
    zone = controller.zone("zigbee_a")
    other_lamp = controller.zone("zigbee_b").devices[0]

    async def scenario() -> None:
        assert zone.online
        lamps = {
            "unrelated": [*zone.devices[:-1], other_lamp],
            "unknown": [*zone.devices[:-1], other_lamp],
            "extra": [*zone.devices, other_lamp],
            "duplicate": [*zone.devices[:-1], zone.devices[0]],
        }[member]
        if member == "unknown":
            client.report(
                BRIDGE_DEVICES,
                [device for device in BRIDGE_DEVICE_LIST if device["friendly_name"] != other_lamp],
            )
        client.report(BRIDGE_GROUPS, [group_report("group_a", lamps)])
        await asyncio.sleep(0)
        assert not zone.online
        assert zone.error == (
            "Bulbs in group: 4/5"
            if member == "duplicate"
            else "Zigbee group has unexpected members"
        )
        with pytest.raises(ServiceUnavailableError, match="Zigbee group is not ready"):
            await controller.patch(zone.id, zone_patch(power=True))
        assert not client.published

    run_live(live, scenario)


def test_conf_uses_final_group_readiness_for_scene_commands(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})

    async def scenario() -> None:
        controller.handle_report(
            BRIDGE_GROUPS,
            [group_report("zigbee_b", zone.devices[1:])],
        )
        assert not zone.online
        await controller.patch(zone.id, zone_patch(disabled=[lamp]))
        await idle(controller)
        assert zone.online
        assert client.published[0] == off
        assert [topic for topic, _ in client.published[1:]] == [
            f"zigbee2mqtt/{device}/set" for device in zone.devices[1:]
        ]

        # A queued scene change must also stop if CONF makes the group unready.
        await controller.patch(zone.id, zone_patch(power=True))
        published = client.published.copy()
        await controller.patch(zone.id, zone_patch(disabled=[]))
        await idle(controller)
        assert not zone.online
        assert not zone.pending
        assert client.published == published

    run_live(live, scenario)


def test_scene_without_lamps_stays_offline() -> None:
    setup = parse_setup(
        {"scenes": [{"id": "empty", "name": "Empty", "kind": "zigbee", "lamps": []}]},
    )
    zone = initial_zones(setup)["empty"]
    bridge = ZigbeeBridge()
    bridge.online = True
    bridge.handle(BRIDGE_GROUPS, [group_report("empty", [])])
    bridge.handle(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
    bridge.update_status(zone, "empty")
    assert not zone.online
    assert zone.error == "Scene has no lamps"


def test_read_devices_keeps_models_and_lights() -> None:
    assert read_devices({"not": "a list"}) is None
    report = [
        "junk",
        {"ieee_address": "0x01"},
        {"ieee_address": "0x02", "friendly_name": "bare"},
        {
            "ieee_address": "0x03",
            "friendly_name": "bulb",
            "definition": {"model": "TS0505B", "exposes": ["junk", {"type": "light"}]},
        },
        {"ieee_address": "0x04", "friendly_name": "odd", "definition": {"model": 7, "exposes": {}}},
    ]
    assert read_devices(report) == [
        BridgeDevice("0x02", "bare", None, light=False),
        BridgeDevice("0x03", "bulb", "TS0505B", light=True),
        BridgeDevice("0x04", "odd", None, light=False),
    ]
    assert read_device_names(report) == {"0x02": "bare", "0x03": "bulb", "0x04": "odd"}
    bridge = ZigbeeBridge()
    assert bridge.light_devices() is None
    bridge.handle(BRIDGE_DEVICES, report)
    assert [device.name for device in bridge.light_devices() or []] == ["bulb"]
    bridge.reset()
    assert bridge.devices is None


def test_part_groups_decide_readiness() -> None:
    lamps = ["l1", "l2", "l3"]
    setup = parse_setup(
        {
            "scenes": [
                {
                    "id": "g",
                    "name": "G",
                    "kind": "zigbee",
                    "lamps": lamps,
                    "subscenes": [["l1"], ["l2", "l3"]],
                },
            ],
        },
    )
    scene = setup.scene("g")
    zone = initial_zones(setup)["g"]
    devices = [
        {"ieee_address": f"0x{n}", "friendly_name": name} for n, name in enumerate(lamps, start=1)
    ]
    bridge = ZigbeeBridge()
    bridge.online = True
    bridge.handle(BRIDGE_DEVICES, devices)

    def members(*names: str) -> list[dict[str, object]]:
        return [{"ieee_address": f"0x{lamps.index(name) + 1}"} for name in names]

    def check(part1: list[str] | None, part2: list[str] | None, scene_group: str = "g") -> None:
        report = [{"friendly_name": "g", "members": members(*lamps)}]
        for name, held in (("g_part1", part1), ("g_part2", part2)):
            if held is not None:
                report.append({"friendly_name": name, "members": members(*held)})
        bridge.handle(BRIDGE_GROUPS, report)
        bridge.update_status(zone, scene_group, scene.part_groups)

    check(["l1"], ["l2", "l3"])
    assert zone.error is None
    check(None, ["l2", "l3"])
    assert not zone.online
    assert zone.error == "Part 1 group: Zigbee group is missing"
    check(["l1"], ["l2"])
    assert zone.error == "Part 2 group: Bulbs in group: 1/2"
    check(["l1"], ["l2", "l3", "l1"])
    assert zone.error == "Part 2 group: Zigbee group has unexpected members"
    # A disabled lamp need not be in its part group.
    zone.disabled = ["l3"]
    check(["l1"], ["l2"])
    assert zone.error is None
    # The scene group is checked first.
    check(["l1"], ["l2"], scene_group="missing")
    assert zone.error == "Zigbee group is missing"
