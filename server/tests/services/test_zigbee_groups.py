import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import pytest

from shm.core.config import Setup
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE, group_request_topic
from shm.runtime import Runtime, RuntimeHost
from shm.services.controller import Controller
from shm.services.setup_editor import edit_scene
from shm.services.zigbee_groups import ZigbeeGroups
from tests.support.mqtt import FakeMqtt
from tests.support.setup import BRIDGE_DEVICE_LIST, SETUP, group_report

ADD = group_request_topic("add")
REMOVE = group_request_topic("remove")
MEMBER_ADD = group_request_topic("members/add")
MEMBER_REMOVE = group_request_topic("members/remove")
RESPONSE = "zigbee2mqtt/bridge/response/group/members/add"

LAMPS_A = SETUP.scenes[2].devices
GROUP_A = SETUP.scenes[2].topic


def run(
    live: tuple[Controller, FakeMqtt],
    groups: list[dict[str, object]],
    scenario: Callable[[Controller, FakeMqtt], Awaitable[None]],
    *,
    devices: Sequence[Mapping[str, object]] = BRIDGE_DEVICE_LIST,
) -> None:
    controller, client = live

    async def main() -> None:
        await controller.start()
        client.connect()
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(BRIDGE_DEVICES, devices)
        client.report(BRIDGE_GROUPS, groups)
        await asyncio.sleep(0)
        try:
            await scenario(controller, client)
        finally:
            await controller.stop()

    asyncio.run(main())


def full_groups(controller: Controller, *, skip: str | None = None) -> list[dict[str, object]]:
    return [
        group_report(scene.topic, list(scene.devices))
        for scene in controller.setup.scenes
        if scene.kind == "zigbee" and scene.topic != skip
    ]


def requests(client: FakeMqtt) -> list[tuple[str, dict[str, Any]]]:
    return client.requests


def test_matching_groups_send_nothing(live: tuple[Controller, FakeMqtt]) -> None:
    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert requests(client) == []

    run(live, full_groups(live[0]), scenario)


def test_missing_group_is_added_once(live: tuple[Controller, FakeMqtt]) -> None:
    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert requests(client) == [(ADD, {"friendly_name": GROUP_A})]
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        assert len(requests(client)) == 1

    run(live, full_groups(live[0], skip=GROUP_A), scenario)


def test_missing_and_extra_members_are_synced_and_resolved_by_ieee(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller = live[0]
    other = controller.setup.scenes[3].devices[0]
    groups = full_groups(controller, skip=GROUP_A)
    groups.append(group_report(GROUP_A, [*LAMPS_A[1:], other]))

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert sorted(requests(client), key=str) == sorted(
            [
                (MEMBER_ADD, {"group": GROUP_A, "device": LAMPS_A[0]}),
                (MEMBER_REMOVE, {"group": GROUP_A, "device": other}),
            ],
            key=str,
        )
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        assert len(requests(client)) == 2

    run(live, groups, scenario)


def test_unknown_member_is_removed_by_address(live: tuple[Controller, FakeMqtt]) -> None:
    groups = full_groups(live[0], skip=GROUP_A)
    group = group_report(GROUP_A, list(LAMPS_A))
    members = group["members"]
    assert isinstance(members, list)
    members.append({"ieee_address": "0xdead", "endpoint": 1})
    groups.append(group)

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert requests(client) == [(MEMBER_REMOVE, {"group": GROUP_A, "device": "0xdead"})]

    run(live, groups, scenario)


def test_requests_repeat_after_the_timeout(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ZigbeeGroups, "timeout", 0.05)

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert len(requests(client)) == 1
        await asyncio.sleep(0.15)
        assert len(requests(client)) >= 2

    run(live, full_groups(live[0], skip=GROUP_A), scenario)


def test_requests_recover_when_the_group_list_changes(live: tuple[Controller, FakeMqtt]) -> None:
    controller = live[0]
    groups = full_groups(controller, skip=GROUP_A)
    groups.append(group_report(GROUP_A, list(LAMPS_A[1:])))

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert len(requests(client)) == 1
        client.report(BRIDGE_GROUPS, groups)
        await asyncio.sleep(0)
        assert len(requests(client)) == 1
        # Another member joined: the earlier request did not take effect, so ask again.
        client.report(BRIDGE_GROUPS, [*groups[:-1], group_report(GROUP_A, list(LAMPS_A[2:]))])
        await asyncio.sleep(0)
        assert [item[1]["device"] for item in requests(client)] == [
            LAMPS_A[0],
            LAMPS_A[0],
            LAMPS_A[1],
        ]

    run(live, groups, scenario)


def test_unpaired_and_disabled_lamps_are_not_added(live: tuple[Controller, FakeMqtt]) -> None:
    controller = live[0]
    controller.zone("zigbee_a").disabled = [LAMPS_A[0]]
    devices = [device for device in BRIDGE_DEVICE_LIST if device["friendly_name"] != LAMPS_A[1]]
    groups = full_groups(controller, skip=GROUP_A)
    groups.append(group_report(GROUP_A, list(LAMPS_A[2:])))

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert requests(client) == []

    run(live, groups, scenario, devices=devices)


def test_error_response_shows_on_the_scene_and_clears(live: tuple[Controller, FakeMqtt]) -> None:
    controller = live[0]
    groups = full_groups(controller, skip=GROUP_A)
    groups.append(group_report(GROUP_A, list(LAMPS_A[1:])))
    zone = controller.zone("zigbee_a")

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        data = {"group": GROUP_A, "device": LAMPS_A[0]}
        client.report(RESPONSE, {"data": data, "status": "error", "error": "Device is busy"})
        await asyncio.sleep(0)
        assert zone.error == "Device is busy"
        assert zone.json()["error"] == "Device is busy"
        client.report(RESPONSE, {"data": data, "status": "ok"})
        await asyncio.sleep(0)
        assert zone.errors.sync is None

        client.report(RESPONSE, {"data": data, "status": "error"})
        await asyncio.sleep(0)
        assert zone.errors.sync == "Group request failed"
        client.report(BRIDGE_GROUPS, full_groups(controller))
        await asyncio.sleep(0)
        assert zone.errors.sync is None

        client.report(RESPONSE, {"data": {"id": "other"}, "status": "error", "error": "x"})
        client.report(RESPONSE, "nope")
        await asyncio.sleep(0)
        assert zone.errors.sync is None

    run(live, groups, scenario)


def test_bridge_offline_clears_sync_errors(live: tuple[Controller, FakeMqtt]) -> None:
    zone = live[0].zone("zigbee_a")

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        zone.errors.sync = "Failed"
        client.report(BRIDGE_STATE, {"state": "offline"})
        await asyncio.sleep(0)
        assert zone.errors.sync is None

    run(live, full_groups(live[0]), scenario)


def test_dropped_groups_are_removed_once_and_only_when_unused(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller = live[0]

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        controller.drop_groups({"old_group", "missing"})
        assert requests(client) == [(REMOVE, {"id": "old_group"})]
        # A group that the new setup still uses is never dropped.
        controller.drop_groups({"zigbee_b"})
        assert len(requests(client)) == 1

    run(live, [*full_groups(controller), group_report("old_group", [])], scenario)


def test_host_replace_queues_groups_of_deleted_scenes(runtime: Runtime) -> None:
    kept = Setup(tuple(s for s in SETUP.scenes if s.id != "zigbee_a"), SETUP.psu)
    host = RuntimeHost(runtime)

    async def main() -> None:
        new = await host.replace(kept)
        assert GROUP_A in new.controller.groups.dropped

    asyncio.run(main())


def test_demo_mode_publishes_nothing(runtime: Runtime) -> None:
    controller = runtime.controller
    controller.mqtt_connected = True
    controller.bridge.online = True
    controller.handle_report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
    controller.handle_report(BRIDGE_GROUPS, [])
    controller.drop_groups({GROUP_A})
    assert controller.groups.sent == {}


PART1, PART2 = f"{GROUP_A}_part1", f"{GROUP_A}_part2"


def split_controller(runtime: Runtime, client: FakeMqtt) -> Controller:
    setup = edit_scene(SETUP, "zigbee_a", {"subscenes": [list(LAMPS_A[:2]), list(LAMPS_A[2:])]})
    env = runtime.env.model_copy(update={"shm_demo": False})
    return Controller(setup, runtime.library, env, mqtt_factory=client.factory)


def test_part_groups_are_added_and_synced(
    runtime: Runtime,
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller = split_controller(runtime, live[1])
    groups = [
        *full_groups(controller),
        # Part 1 lacks a lamp and holds a foreign one; part 2 does not exist yet.
        group_report(PART1, [LAMPS_A[0], LAMPS_A[3]]),
    ]

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert sorted(requests(client), key=str) == sorted(
            [
                (MEMBER_ADD, {"group": PART1, "device": LAMPS_A[1]}),
                (MEMBER_REMOVE, {"group": PART1, "device": LAMPS_A[3]}),
                (ADD, {"friendly_name": PART2}),
            ],
            key=str,
        )
        # A failed part request is shown on the scene.
        client.report(
            "zigbee2mqtt/bridge/response/group/add",
            {"status": "error", "error": "No", "data": {"friendly_name": PART2}},
        )
        await asyncio.sleep(0)
        assert controller.zone("zigbee_a").errors.sync == "No"

    run((controller, live[1]), groups, scenario)


def test_part_group_skips_disabled_lamps(
    runtime: Runtime,
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller = split_controller(runtime, live[1])
    controller.zone("zigbee_a").disabled = [LAMPS_A[2]]
    groups = [*full_groups(controller), group_report(PART1, list(LAMPS_A[:2]))]
    groups.append(group_report(PART2, list(LAMPS_A[3:])))

    async def scenario(controller: Controller, client: FakeMqtt) -> None:
        assert requests(client) == []

    run((controller, live[1]), groups, scenario)


def test_host_replace_queues_dropped_part_groups(runtime: Runtime) -> None:
    split = edit_scene(SETUP, "zigbee_a", {"subscenes": [list(LAMPS_A[:2]), list(LAMPS_A[2:])]})
    three = edit_scene(split, "zigbee_a", {"subscenes": [[a] for a in LAMPS_A[:2]] + [LAMPS_A[2:]]})
    host = RuntimeHost(runtime)

    async def main() -> None:
        # Splitting adds groups and drops none.
        assert (await host.replace(split)).controller.groups.dropped == set()
        assert (await host.replace(three)).controller.groups.dropped == set()
        # Two parts again: part 3 is gone. Then no split: both part groups are gone.
        fewer = await host.replace(split)
        assert fewer.controller.groups.dropped == {f"{GROUP_A}_part3"}
        whole = await host.replace(SETUP)
        assert whole.controller.groups.dropped == {PART1, PART2}

    asyncio.run(main())
