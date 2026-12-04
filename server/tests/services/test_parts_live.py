"""Subscenes over the fake broker: part group commands, OFF, settle and part group reports."""

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic

import pytest

from shm.core.env import EnvSettings
from shm.core.errors import InvalidInputError
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.devices.adapters import ZigbeeGroupAdapter, zigbee_broadcasts
from shm.devices.zones import ZonePatch
from shm.services.controller import Controller
from shm.services.library import Library
from shm.services.pacing import BroadcastWindow
from shm.services.presets import PresetService
from shm.services.setup_editor import edit_scene
from tests.support.mqtt import FakeMqtt, idle
from tests.support.setup import BRIDGE_DEVICE_LIST, SETUP, group_report

LAMPS = list(SETUP.scene("zigbee_a").devices)
SPLIT = edit_scene(SETUP, "zigbee_a", {"subscenes": [LAMPS[:2], LAMPS[2:]]})
GROUP = "zigbee2mqtt/group_a/set"
PART_1 = "zigbee2mqtt/group_a_part1/set"
PART_2 = "zigbee2mqtt/group_a_part2/set"


@pytest.fixture
def split(monkeypatch: pytest.MonkeyPatch) -> tuple[Controller, FakeMqtt]:
    monkeypatch.setattr(ZigbeeGroupAdapter, "interval", 0.02)
    monkeypatch.setattr(ZigbeeGroupAdapter, "settle_delay", 0.05)
    monkeypatch.setattr(ZigbeeGroupAdapter, "hold", 0.1)
    monkeypatch.setattr(ZigbeeGroupAdapter, "quiet", 0.03)
    client = FakeMqtt()
    controller = Controller(
        SPLIT,
        Library(SPLIT),
        EnvSettings(shm_demo=False),
        mqtt_factory=client.factory,
    )
    controller.transport.window = BroadcastWindow(8, 0.5)
    return controller, client


def run(split: tuple[Controller, FakeMqtt], scenario: Callable[[], Awaitable[None]]) -> None:
    controller, client = split
    groups = [
        group_report(name, list(lamps))
        for scene in SPLIT.scenes
        if scene.kind == "zigbee"
        for name, lamps in ((scene.topic, scene.devices), *scene.part_groups)
    ]

    async def main() -> None:
        await controller.start()
        client.connect()
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(BRIDGE_GROUPS, groups)
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        try:
            await scenario()
        finally:
            await controller.stop()

    asyncio.run(main())


def parts(**values: dict[str, float]) -> ZonePatch:
    return ZonePatch.model_validate({"parts": values})


def test_on_goes_to_the_part_groups_and_off_to_the_scene_group(
    split: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = split
    zone = controller.zones["zigbee_a"]
    window = BroadcastWindow(8, 0.3)

    async def scenario() -> None:
        assert zone.online, zone.error
        controller.transport.window = window
        await controller.patch(zone.id, ZonePatch(power=True))
        async with asyncio.timeout(1):
            while len(client.published) < 4:  # noqa: ASYNC110 - polling the fake transport
                await asyncio.sleep(0.005)
        # Raw level and colour per part: 4 broadcasts, not 6.
        assert [topic for topic, _ in client.published] == [PART_1, PART_1, PART_2, PART_2]
        assert window.free(monotonic()) == 8 - 4
        await idle(controller)
        # The settle correction then tells Zigbee2MQTT the level (and so ON) of each part.
        level = round(60 * 254 / 100)
        assert client.published[4:] == [
            (PART_1, {"brightness": level, "transition": 0}),
            (PART_2, {"brightness": level, "transition": 0}),
        ]
        client.published.clear()
        await controller.patch(zone.id, ZonePatch(power=False))
        await idle(controller)
        assert client.published == [(GROUP, {"state": "OFF"})]
        assert zigbee_broadcasts({"state": "OFF"}) == 1

    run(split, scenario)


def test_settle_corrects_each_part_topic(split: tuple[Controller, FakeMqtt]) -> None:
    controller, client = split
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        await controller.patch(zone.id, ZonePatch(power=True))
        await idle(controller)
        client.published.clear()
        await controller.patch(zone.id, parts(**{"1": {"brightness": 20.0}}))
        await controller.patch(zone.id, parts(**{"2": {"brightness": 40.0}}))
        await idle(controller)

    run(split, scenario)
    raw = [topic for topic, payload in client.published if "command" in payload]
    assert set(raw) == {PART_1, PART_2}
    assert client.published[-2:] == [
        (PART_1, {"brightness": 51, "transition": 0}),
        (PART_2, {"brightness": 102, "transition": 0}),
    ]


def test_mask_moves_a_pending_part_level_to_its_lit_lamps(
    split: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = split
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        await controller.patch(zone.id, ZonePatch(power=True))
        await idle(controller)
        client.published.clear()
        await controller.patch(zone.id, parts(**{"2": {"brightness": 20.0}}))
        async with asyncio.timeout(1):
            while not client.published:  # noqa: ASYNC110 - polling the fake transport
                await asyncio.sleep(0.005)
        assert client.published[0][0] == PART_2
        client.published.clear()
        await controller.patch(zone.id, ZonePatch(active=[*LAMPS[:2], LAMPS[2]]))
        await idle(controller)

    run(split, scenario)
    assert client.published == [
        (f"zigbee2mqtt/{LAMPS[3]}/set", {"state": "OFF"}),
        (f"zigbee2mqtt/{LAMPS[4]}/set", {"state": "OFF"}),
        (f"zigbee2mqtt/{LAMPS[2]}/set", {"brightness": 51, "transition": 0}),
    ]


def test_part_group_reports_mark_health_and_never_flip_power(
    split: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = split
    zone = controller.zones["zigbee_a"]
    topics = {call.args[0] for call in client.client.subscribe.call_args_list}

    async def scenario() -> None:
        topics.update(call.args[0] for call in client.client.subscribe.call_args_list)
        await controller.patch(zone.id, ZonePatch(power=True))
        await idle(controller)
        await asyncio.sleep(0.15)
        client.report("zigbee2mqtt/group_a_part2", {"state": "OFF", "brightness": 10})
        await asyncio.sleep(0)
        assert (zone.power, zone.parts[1].brightness) == (True, 60.0)
        client.report("zigbee2mqtt/group_a_part2", {"state": "ON", "brightness": 127})
        await asyncio.sleep(0)
        assert (zone.power, zone.parts[1].brightness, zone.parts[0].brightness) == (
            True,
            50.0,
            60.0,
        )
        client.report("zigbee2mqtt/group_a_part1", {"error": "lamp fault"})
        await asyncio.sleep(0)
        assert zone.error == "lamp fault"

    run(split, scenario)
    assert {"zigbee2mqtt/group_a_part1", "zigbee2mqtt/group_a_part2"} <= topics


def test_patch_rejects_parts_beyond_the_scene_before_any_change(
    split: tuple[Controller, FakeMqtt],
) -> None:
    controller, _ = split
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        before = zone.json()
        with pytest.raises(InvalidInputError, match="Unknown part: 3"):
            await controller.patch(
                zone.id,
                parts(**{"1": {"hue": 1.0}, "3": {"hue": 1.0}}),
            )
        assert zone.json() == before
        await controller.patch(zone.id, parts(**{"2": {"hue": 1.0}}))
        assert (zone.power, zone.parts[1].hue) == (False, 1.0)

    run(split, scenario)


def test_presets_keep_each_device_and_load_into_the_part_groups(
    split: tuple[Controller, FakeMqtt],
) -> None:
    controller, _ = split
    presets = PresetService(controller, controller.library)
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        await controller.patch(zone.id, parts(**{"1": {"hue": 11.0}, "2": {"hue": 22.0}}))
        saved = await presets.save(zone.id, 1, None)
        hues = {lamp: values["hue"] for lamp, values in saved["state"]["devices"].items()}
        assert hues == dict.fromkeys(LAMPS[:2], 11.0) | dict.fromkeys(LAMPS[2:], 22.0)
        await controller.patch(zone.id, parts(**{"1": {"hue": 1.0}}))
        await presets.load(zone.id, 1)
        assert [part.hue for part in zone.parts] == [11.0, 22.0]

    run(split, scenario)


def test_settle_cost_beyond_the_spare_window_does_not_wait_for_ever(
    split: tuple[Controller, FakeMqtt],
) -> None:
    controller, _ = split
    sender = controller.transport._senders["zigbee_a"]

    async def scenario() -> None:
        async with asyncio.timeout(1):
            assert await sender._idle(0, 50)

    run(split, scenario)
