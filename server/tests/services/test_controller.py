import asyncio
import json
import math
import os
import threading
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime
from time import monotonic
from typing import Any, cast
from unittest.mock import DEFAULT, Mock, patch

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from shm.core.errors import ServiceUnavailableError
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.devices.adapters import StripAdapter, ZigbeeGroupAdapter, level_command
from shm.devices.zones import ZonePatch
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.controller import Controller
from shm.services.library import Library
from shm.services.mqtt import lamp_off, scene_sender
from shm.services.pacing import BroadcastWindow, Plan, plan_send
from shm.services.presets import PresetService
from shm.services.schedule import ScheduleService
from shm.services.scheduler import Scheduler
from tests.support.setup import ADAPTERS, BRIDGE_DEVICE_LIST, group_report


def test_reports_update_zones_and_group_status(runtime: Runtime) -> None:
    controller = runtime.controller
    zone = controller.zone("zigbee_a")

    async def scenario() -> None:
        controller.handle_report(BRIDGE_STATE, {"state": "online"})
        controller.handle_report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        controller.handle_report(
            BRIDGE_GROUPS,
            [group_report("group_a", zone.devices[:2]), "junk"],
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
    """A Paho client substitute with explicit broker events and recorded publishes."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.rc = mqtt.MQTT_ERR_SUCCESS
        self.client = Mock(spec=mqtt.Client, publish=self.publish)

    def factory(self) -> mqtt.Client:
        return cast("mqtt.Client", self.client)

    def publish(self, topic: str, payload: str, **_options: object) -> mqtt.MQTTMessageInfo:
        self.published.append((topic, json.loads(payload)))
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


def test_time_error_survives_reports_and_clears_on_accepted_patch(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    scene = controller.zone("zigbee_a")
    controller.library.add_entry(
        scene.id,
        {"time": "07:30", "days": [0], "action": {"preset": 1}},
    )
    error = "TIME 07:30: Empty slot"

    async def scenario() -> None:
        await scheduler_for(controller).run_due(datetime.fromisoformat("2026-10-05T07:30:00"))
        assert controller.snapshot()[scene.id]["error"] == error

        client.report("zigbee2mqtt/group_a", {"error": "Device error"})
        await asyncio.sleep(0)
        assert scene.error == error
        client.report("zigbee2mqtt/group_a", {"state": "ON"})
        await asyncio.sleep(0)
        assert scene.power
        assert scene.error == error

        client.report(BRIDGE_GROUPS, [group_report("group_a", scene.devices[:-1])])
        await asyncio.sleep(0)
        assert not scene.online
        assert scene.error == error
        with pytest.raises(ServiceUnavailableError, match="Zigbee group is not ready"):
            await controller.patch(scene.id, ZonePatch(power=False))
        assert scene.error == error

        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        await asyncio.sleep(0)
        assert scene.online
        assert scene.error == error
        await controller.patch(scene.id, ZonePatch(power=False))
        assert controller.snapshot()[scene.id]["error"] is None
        await idle(controller)

    run_live(live, scenario)


@pytest.mark.parametrize("failure", ["publish", "bridge", "group"])
def test_time_retries_a_failed_queued_command_during_its_minute(
    live: tuple[Controller, FakeMqtt],
    failure: str,
) -> None:
    controller, client = live
    scheduler = scheduler_for(controller)
    now = datetime.fromisoformat("2026-10-05T07:30:00")
    scene = controller.zone("zigbee_a")
    topic = controller.adapters[scene.id].topic
    for zone_id in (scene.id, "strip_a"):
        controller.library.add_entry(
            zone_id,
            {"time": "07:30", "days": [0], "action": {"power": False}},
        )

    async def scenario() -> None:
        groups = bridge_group_list(controller)
        if failure == "publish":
            # Decline the Zigbee command only, so the other scene can succeed on this tick.
            def publish(target: str, payload: str, **options: object) -> mqtt.MQTTMessageInfo:
                if target == topic:
                    failed = mqtt.MQTTMessageInfo(0)
                    failed.rc = mqtt.MQTT_ERR_NO_CONN
                    return failed
                return client.publish(target, payload, **options)

            client.client.publish = Mock(side_effect=publish)
        elif failure == "bridge":
            client.report(BRIDGE_STATE, {"state": "offline"})
        else:
            client.report(BRIDGE_GROUPS, [])

        await scheduler.run_due(now)
        await scheduler.run_due(now.replace(second=5))
        assert scene.revision == 1
        assert client.published == []
        await asyncio.sleep(0)
        await idle(controller)
        assert [sent_topic for sent_topic, _ in client.published] == [
            controller.adapters["strip_a"].topic,
        ]

        client.client.publish = client.publish
        client.report(BRIDGE_STATE, {"state": "online"})
        client.report(BRIDGE_GROUPS, groups)
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        await scheduler.run_due(now.replace(second=15))
        await idle(controller)
        await scheduler.run_due(now.replace(second=30))
        assert scene.revision == 2
        assert controller.zone("strip_a").revision == 1
        assert client.published[-1] == (topic, {"state": "OFF"})

    run_live(live, scenario)


def test_time_retries_a_partial_group_publish_and_keeps_its_broadcast_cost(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    scheduler = scheduler_for(controller)
    now = datetime.fromisoformat("2026-10-05T07:30:00")
    scene = controller.zone("zigbee_a")
    adapter = controller.adapters[scene.id]
    window = controller.transport.window = BroadcastWindow(8, 11)
    preset = {**scene.json(), "power": True, "hue": 100, "brightness": 20}
    controller.library.store(scene.id, 1, preset)
    controller.library.add_entry(scene.id, {"time": "07:30", "days": [0], "action": {"preset": 1}})

    async def scenario() -> None:
        await controller.patch(scene.id, ZonePatch(power=True))
        await idle(controller)
        assert window.free(monotonic()) == 5
        client.published.clear()

        rejected = mqtt.MQTTMessageInfo(0)
        rejected.rc = mqtt.MQTT_ERR_NO_CONN
        with patch.object(
            client.client,
            "publish",
            wraps=client.publish,
            side_effect=[DEFAULT, rejected],
        ) as publish:
            await scheduler.run_due(now)
            await idle(controller)

        (colour,) = client.published
        assert colour[0] == adapter.topic
        assert colour[1]["color"] == {"hue": 100, "saturation": 100}
        assert publish.call_count == 2
        assert json.loads(publish.call_args.args[1])["command"]["payload"]["level"] == 51
        assert scene.error == mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)
        assert window.free(monotonic()) == 4

        await scheduler.run_due(now.replace(second=15))
        await idle(controller)
        await scheduler.run_due(now.replace(second=30))
        assert client.published == [colour, (adapter.topic, adapter.payload(scene))]
        assert scene.revision == 3
        assert scene.error is None
        assert window.free(monotonic()) == 1

    run_live(live, scenario)


@pytest.mark.parametrize("supersede", [None, "scene", "entry", "delete"])
def test_time_drops_failed_publish_on_expiry_or_superseding_edit(
    live: tuple[Controller, FakeMqtt],
    caplog: pytest.LogCaptureFixture,
    supersede: str | None,
) -> None:
    controller, client = live
    scheduler = scheduler_for(controller)
    now = datetime.fromisoformat("2026-10-05T07:30:00")
    scene = controller.zone("strip_a")
    fields = {"time": "07:30", "days": [0], "action": {"power": False}}
    entry, _ = controller.library.add_entry(scene.id, fields)
    schedule = ScheduleService(controller, controller.library)

    async def scenario() -> None:
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await scheduler.run_due(now.replace(second=45))
        await idle(controller)
        assert scene.revision == 1
        assert scene.error == mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)

        client.rc = mqtt.MQTT_ERR_SUCCESS
        if supersede == "scene":
            await controller.patch(scene.id, ZonePatch(power=True))
            await idle(controller)
        elif supersede == "entry":
            await schedule.update(scene.id, entry["id"], fields)
        elif supersede == "delete":
            await schedule.remove(scene.id, entry["id"])
        revision, publishes = scene.revision, client.published.copy()
        if supersede:
            await scheduler.run_due(now.replace(second=59))
        await scheduler.run_due(now.replace(minute=31))
        assert scene.revision == revision
        assert client.published == publishes

    run_live(live, scenario)
    assert caplog.messages == (
        []
        if supersede
        else [
            f"Skipped schedule entry {entry['id']} for scene strip_a at 2026-10-05 07:30: "
            f"{mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)}",
        ]
    )


def test_time_treats_a_deduplicated_command_as_success(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    scheduler = scheduler_for(controller)
    now = datetime.fromisoformat("2026-10-05T07:30:00")
    scene = controller.zone("strip_a")
    controller.library.add_entry(
        scene.id,
        {"time": "07:30", "days": [0], "action": {"power": False}},
    )

    async def scenario() -> None:
        await controller.patch(scene.id, ZonePatch(power=False))
        await idle(controller)
        await scheduler.run_due(now)
        await idle(controller)
        await scheduler.run_due(now.replace(second=15))
        assert scene.revision == 2
        assert len(client.published) == 1
        assert not scheduler._waiting

    run_live(live, scenario)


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

    run_live(live, scenario)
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

    run_live(live, scenario)
    level, colour, sync = (payload for _, payload in client.published[1:])
    assert level["command"]["payload"]["level"] == 51
    assert colour["color"] == {"hue": 100, "saturation": 100}
    # Paced apart, the colour fades over the gap since the previous command.
    assert colour["transition"] > 0
    assert sync == {"brightness": 51, "transition": 0}


def test_off_during_settle_drops_pending_brightness(live: tuple[Controller, FakeMqtt]) -> None:
    controller, client = live
    group = "zigbee2mqtt/group_a/set"

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await idle(controller)
        await controller.patch("zigbee_a", ZonePatch(brightness=20))
        async with asyncio.timeout(1):
            while len(client.published) < 2:  # noqa: ASYNC110 - polling the fake transport
                await asyncio.sleep(0.005)
        assert "command" in client.published[-1][1]
        client.published.clear()
        await controller.patch("zigbee_a", ZonePatch(power=False))
        await idle(controller)

    run_live(live, scenario)
    assert client.published == [(group, {"state": "OFF"})]


@pytest.mark.parametrize("initial_mask", [False, True], ids=["group", "per-lamp"])
def test_mask_during_settle_keeps_only_still_lit_targets(
    live: tuple[Controller, FakeMqtt],
    initial_mask: bool,
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_a"]
    kept, masked = zone.devices[:2]
    kept_topic = f"zigbee2mqtt/{kept}/set"
    masked_topic = f"zigbee2mqtt/{masked}/set"
    group = "zigbee2mqtt/group_a/set"

    async def scenario() -> None:
        active = zone.devices[:2] if initial_mask else zone.devices
        await controller.patch(zone.id, ZonePatch(power=True, active=active))
        await idle(controller)
        client.published.clear()
        await controller.patch(zone.id, ZonePatch(brightness=20))
        raw_topics = [kept_topic, masked_topic] if initial_mask else [group]
        async with asyncio.timeout(1):
            while len(client.published) < len(raw_topics):  # noqa: ASYNC110 - fake transport
                await asyncio.sleep(0.005)
        assert [topic for topic, payload in client.published if "command" in payload] == raw_topics
        client.published.clear()
        await controller.patch(zone.id, ZonePatch(active=[kept]))
        await idle(controller)

    run_live(live, scenario)
    turned_off = [masked] if initial_mask else zone.devices[1:]
    expected: list[tuple[str, dict[str, Any]]] = [
        (f"zigbee2mqtt/{device}/set", {"state": "OFF"}) for device in turned_off
    ]
    expected.append((kept_topic, {"brightness": 51, "transition": 0}))
    assert client.published == expected


def test_per_lamp_settle_keeps_idle_delay_with_a_full_broadcast_window(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, client = live
    zone = controller.zone("zigbee_a")
    adapter = controller.adapters[zone.id]
    assert isinstance(adapter, ZigbeeGroupAdapter)
    lamp = zone.devices[0]
    topic = f"zigbee2mqtt/{lamp}/set"
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(scene_sender, "time", Mock(monotonic=clock))
    waiting_for_idle = asyncio.Event()
    idle_elapsed = asyncio.Event()

    async def wait_for_idle(wake: Coroutine[Any, Any, bool], delay: float) -> bool:
        wake.close()
        assert not waiting_for_idle.is_set(), "per-lamp settle waited for a broadcast slot"
        assert delay == adapter.settle_delay
        waiting_for_idle.set()
        await idle_elapsed.wait()
        raise TimeoutError

    async def scenario() -> None:
        await controller.patch(zone.id, ZonePatch(power=True, active=[lamp]))
        await idle(controller)
        client.published.clear()

        clock.return_value = adapter.interval
        window = controller.transport.window
        window.add(window.limit, clock.return_value)
        monkeypatch.setattr(scene_sender, "asyncio", Mock(wraps=asyncio, wait_for=wait_for_idle))
        await controller.patch(zone.id, ZonePatch(brightness=20))
        async with asyncio.timeout(1):
            await waiting_for_idle.wait()
            assert client.published == [(topic, level_command(51))]
            idle_elapsed.set()
            await idle(controller)

        assert client.published == [
            (topic, level_command(51)),
            (topic, {"brightness": 51, "transition": 0}),
        ]
        assert window.free(clock.return_value) == 0

    run_live(live, scenario)


def test_reserved_broadcast_waits_for_the_fader_to_rest(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    # Power on costs 3 of 4 entries; only the reserved one is left for the drag.
    controller.transport.window = BroadcastWindow(4, 10)

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await asyncio.sleep(0)
        for value in range(10, 20):
            await controller.patch("zigbee_a", ZonePatch(brightness=value))
            await asyncio.sleep(0.01)
        assert len(client.published) == 1
        await asyncio.sleep(0.06)
        await controller.stop()

    run_live(live, scenario)
    assert len(client.published) == 2
    final = client.published[1][1]["command"]["payload"]
    assert final["level"] == round(19 * 254 / 100)
    # The final command fades no longer than the adapter interval.
    assert final["transtime"] <= 1


@pytest.mark.parametrize("interval_elapsed", [True, False])
def test_mask_replans_a_waiting_group_send_with_a_full_window(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
    interval_elapsed: bool,
) -> None:
    controller, client = live
    controller.transport.window = BroadcastWindow(3, 10)
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(scene_sender, "time", Mock(monotonic=clock))
    plans: asyncio.Queue[tuple[int, Plan]] = asyncio.Queue()

    def record_plan(*args: Any, **kwargs: Any) -> Plan:
        plan = plan_send(*args, **kwargs)
        plans.put_nowait((kwargs["cost"], plan))
        return plan

    monkeypatch.setattr(scene_sender, "plan_send", record_plan)

    async def scenario() -> None:
        zone = controller.zone("zigbee_a")
        adapter = controller.adapters["zigbee_a"]
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await asyncio.sleep(0)
        assert len(client.published) == 1
        assert plans.get_nowait()[0] == 3

        await controller.patch("zigbee_a", ZonePatch(brightness=10))
        assert await asyncio.wait_for(plans.get(), 0.5) == (1, Plan(10))

        if interval_elapsed:
            clock.return_value = adapter.interval
        await controller.patch("zigbee_a", ZonePatch(active=zone.devices[:1], brightness=20))
        if not interval_elapsed:
            assert await asyncio.wait_for(plans.get(), 0.5) == (0, Plan(adapter.interval))
            assert len(client.published) == 1
            await controller.patch("zigbee_a", ZonePatch(brightness=30))
            assert await asyncio.wait_for(plans.get(), 0.5) == (0, Plan(adapter.interval))
            assert len(client.published) == 1
            clock.return_value = adapter.interval
        assert await asyncio.wait_for(plans.get(), 0.5) == (0, Plan(0))
        assert controller.transport.window.free(clock.return_value) == 0
        brightness = 20 if interval_elapsed else 30
        assert client.published[1:] == [
            (f"zigbee2mqtt/{zone.devices[0]}/set", level_command(round(brightness * 254 / 100))),
            *((f"zigbee2mqtt/{device}/set", {"state": "OFF"}) for device in zone.devices[1:]),
        ]

    run_live(live, scenario)


def test_stale_reports_do_not_roll_back_while_commands_are_recent(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, _ = live
    zone = controller.zones["zigbee_a"]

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

    run_live(live, scenario)
    assert zone.brightness == 50


def test_reconnect_makes_the_next_command_complete(live: tuple[Controller, FakeMqtt]) -> None:
    controller, client = live
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await idle(controller)
        client.connect()
        await asyncio.sleep(0)
        await controller.patch("zigbee_a", ZonePatch(brightness=40))
        await idle(controller)

    run_live(live, scenario)
    assert client.published[-1] == ("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(zone))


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
            await controller.patch(zone.id, ZonePatch(power=True))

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
    change = ZonePatch(power=True, brightness=80, hue=30)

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
        await controller.patch(zone.id, ZonePatch(power=True))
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
        await controller.patch(zone.id, ZonePatch(power=False))
        await idle(controller)
        initial = [(adapter.topic, {"state": "OFF"})]
        assert client.published == initial
        free = window.free(clock.return_value)

        await controller.patch(zone.id, ZonePatch(power=True))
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

        await controller.patch(zone.id, ZonePatch(power=True, brightness=40))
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
            await controller.patch(zone.id, ZonePatch(power=True))
        assert not client.published

    run_live(live, scenario)


@pytest.mark.parametrize(
    ("reported_power", "held", "masked"),
    [
        pytest.param("OFF", False, False, id="external-off"),
        pytest.param("OFF", True, False, id="held-off"),
        pytest.param("OFF", False, True, id="masked-off"),
        pytest.param("ON", False, False, id="equivalent-level"),
    ],
)
def test_report_clears_preset_and_invalidates_commands_only_when_managed_values_change(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
    reported_power: str,
    held: bool,
    masked: bool,
) -> None:
    controller, client = live
    zone = controller.zones["zigbee_a"]
    monkeypatch.setattr(ZigbeeGroupAdapter, "hold", math.inf if held else 0)
    republish = reported_power == "OFF" and not held and not masked

    async def scenario() -> None:
        active = zone.devices[:1] if masked else zone.devices
        await controller.patch(zone.id, ZonePatch(power=True, brightness=80, active=active))
        presets = PresetService(controller, controller.library)
        await presets.save(zone.id, 1, None)
        await presets.load(zone.id, 1)
        await idle(controller)
        initial = client.published.copy()
        assert initial[0][1]["state"] == "ON"
        assert zone.preset == 1

        client.report("zigbee2mqtt/group_a", {"state": reported_power, "brightness": 203})
        await asyncio.sleep(0)
        assert zone.power is not republish
        assert zone.brightness == 80
        assert zone.preset == (None if republish else 1)
        assert client.published == initial

        await controller.patch(zone.id, ZonePatch(power=True))
        await idle(controller)
        assert client.published == (initial * 2 if republish else initial)

    run_live(live, scenario)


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

    run_live(live, scenario)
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
        error = mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)
        assert controller.snapshot()[zone.id]["error"] == error

        client.report("zigbee2mqtt/zigbee_b", {"state": "OFF"})
        await asyncio.sleep(0)
        assert zone.error == error
        client.report("zigbee2mqtt/group_a", {"state": "OFF"})
        await asyncio.sleep(0)
        assert zone.error == error

        client.rc = mqtt.MQTT_ERR_SUCCESS
        await controller.patch("zigbee_b", ZonePatch(power=True))
        await idle(controller)
        assert zone.error == error

        await controller.patch(zone.id, ZonePatch(brightness=40))
        assert zone.error == error
        controller.handle_report(BRIDGE_GROUPS, [group_report("group_a", zone.devices[:-1])])
        await idle(controller)
        assert not zone.online
        assert zone.error == error
        assert [topic for topic, _ in client.published].count("zigbee2mqtt/group_a/set") == 1

        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
        await asyncio.sleep(0)
        assert zone.online
        assert zone.error == error
        await controller.patch(zone.id, ZonePatch(brightness=40))
        await idle(controller)

    run_live(live, scenario)
    assert client.published[-1] == ("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(zone))
    assert zone.error is None


def test_successful_strip_send_clears_error_while_waiting_for_report(
    live: tuple[Controller, FakeMqtt],
) -> None:
    controller, client = live
    zone = controller.zone("strip_a")

    async def scenario() -> None:
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, ZonePatch(power=True))
        await idle(controller)
        assert zone.error == mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)

        client.rc = mqtt.MQTT_ERR_SUCCESS
        await controller.patch(zone.id, ZonePatch(power=True))
        await idle(controller)
        assert zone.error is None
        assert zone.pending

    run_live(live, scenario)


def test_disabled_lamp_is_switched_off_once(live: tuple[Controller, FakeMqtt]) -> None:
    controller, client = live

    async def scenario() -> None:
        await controller.patch("zigbee_b", ZonePatch(power=True))
        await idle(controller)
        await controller.patch("zigbee_b", ZonePatch(disabled=["zigbee_b_2"]))
        await idle(controller)
        assert controller.zone("zigbee_b").online
        await controller.patch("zigbee_b", ZonePatch(hue=5))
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
        await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
        await idle(controller)
        assert zone.online
        assert client.published[0] == off
        assert [topic for topic, _ in client.published[1:]] == [
            f"zigbee2mqtt/{device}/set" for device in zone.devices[1:]
        ]

        # A queued scene change must also stop if CONF makes the group unready.
        await controller.patch(zone.id, ZonePatch(power=True))
        published = client.published.copy()
        await controller.patch(zone.id, ZonePatch(disabled=[]))
        await idle(controller)
        assert not zone.online
        assert not zone.pending
        assert client.published == published

    run_live(live, scenario)


def test_patch_coalesces_updates_for_a_blocked_subscriber(runtime: Runtime) -> None:
    controller = runtime.controller

    async def scenario() -> None:
        slow = controller.panels.subscribe()
        healthy = controller.panels.subscribe()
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
    monkeypatch.setattr("shm.services.mqtt.lamp_off.OFF_RETRY_S", 0.02)
    zone = controller.zones["zigbee_b"]
    lamp = zone.devices[0]
    off = (f"zigbee2mqtt/{lamp}/set", {"state": "OFF"})

    async def scenario() -> None:
        client.rc = mqtt.MQTT_ERR_NO_CONN
        await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
        assert controller.library.disabled[zone.id] == [lamp]
        assert lamp not in zone.active
        controller.handle_report("zigbee2mqtt/zigbee_b", {"state": "OFF"})
        assert zone.error
        assert lamp in zone.error
        await controller.patch(zone.id, ZonePatch(hue=60))
        assert zone.error
        assert lamp in zone.error
        await idle(controller)
        client.rc = mqtt.MQTT_ERR_SUCCESS
        await asyncio.sleep(0.06)
        assert client.published.count(off) == 2
        assert zone.error == mqtt.error_string(mqtt.MQTT_ERR_NO_CONN)
        await controller.patch(zone.id, ZonePatch(hue=60))
        await idle(controller)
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
        await controller.patch("zigbee_a", ZonePatch(power=True))
        await idle(controller)
        await controller.patch("zigbee_a", ZonePatch(brightness=20))
        while len(client.published) < 2:  # noqa: ASYNC110 - polling the fake transport
            await asyncio.sleep(0.005)
        await controller.patch("zigbee_a", ZonePatch(disabled=[lamp]))
        if new_brightness is not None:
            await controller.patch("zigbee_a", ZonePatch(brightness=new_brightness))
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
        await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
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
        await controller.patch(zone.id, ZonePatch(power=True))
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
        await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
        assert client.published == [off]
        assert zone.errors.conf_off == f"CONF OFF {lamp}: {mqtt.error_string(client.rc)}"
        assert open_library(runtime).pending_off == {zone.id: [lamp]}
        if cancel:
            await controller.patch(zone.id, ZonePatch(disabled=[]))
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
            await controller.patch(zone.id, ZonePatch(disabled=[lamp]))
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


async def start_commands_waiting_for_shutdown(
    controller: Controller,
    client: FakeMqtt,
) -> list[asyncio.Task[None]]:
    client.connect()
    client.report("shm/strip/strip_a/state", {"brightness": 43})
    client.report(BRIDGE_STATE, {"state": "online"})
    client.report(BRIDGE_GROUPS, bridge_group_list(controller))
    client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
    await asyncio.sleep(0)
    assert controller.zones["strip_a"].brightness == 43
    client.client.subscribe.assert_any_call(BRIDGE_DEVICES)
    assert client.client.subscribe.call_count == len(controller.zones) + 3
    await controller.patch("zigbee_a", ZonePatch(power=True))
    await asyncio.sleep(0)
    await controller.patch("zigbee_a", ZonePatch(brightness=10))
    await asyncio.sleep(0)
    sender = controller.transport.sender_task("zigbee_a")
    assert sender is not None
    assert not sender.done()
    assert len(client.published) == 1

    client.rc = mqtt.MQTT_ERR_NO_CONN
    await controller.patch("zigbee_a", ZonePatch(disabled=["zigbee_a_1"]))
    retry = controller.transport.lamp_off.retry_task
    assert retry is not None
    return [sender, retry]


def test_lifespan_awaits_schedule_and_transport_and_ignores_late_reports(
    runtime: Runtime,
) -> None:
    client = FakeMqtt()
    env = runtime.env.model_copy(update={"shm_demo": False})
    live_runtime = Runtime(env, runtime.setup, runtime.library, mqtt_factory=client.factory)
    controller = live_runtime.controller
    controller.transport.window = BroadcastWindow(4, 10)
    app = create_app(live_runtime)
    calls: list[str] = []

    async def scenario() -> None:
        scheduled = asyncio.Event()
        loop_thread = threading.get_ident()
        tasks: list[asyncio.Task[None]] = []

        async def run_due(_now: object) -> None:
            scheduled.set()
            try:
                await asyncio.Future[None]()
            finally:
                calls.append("schedule stopped")

        def disconnect() -> None:
            assert threading.get_ident() != loop_thread
            assert all(task.cancelled() for task in tasks)
            calls.append("disconnect")
            client.report("shm/strip/strip_a/state", {"brightness": 99})

        def loop_stop() -> None:
            assert threading.get_ident() != loop_thread
            calls.append("loop stopped")

        async def interrupt_lifespan() -> None:
            async with app.router.lifespan_context(app):
                await scheduled.wait()
                tasks.extend(await start_commands_waiting_for_shutdown(controller, client))
                raise RuntimeError("lifespan interrupted")

        client.client.disconnect.side_effect = disconnect
        client.client.loop_stop.side_effect = loop_stop
        with (
            patch.object(live_runtime.scheduler, "run_due", run_due),
            pytest.raises(RuntimeError, match="lifespan interrupted"),
        ):
            await interrupt_lifespan()

        assert calls == ["schedule stopped", "disconnect", "loop stopped"]
        assert controller.zones["strip_a"].brightness == 43
        assert len(client.published) == 2
        client.report("shm/strip/strip_a/state", {"brightness": 100})
        await asyncio.sleep(0)
        assert controller.zones["strip_a"].brightness == 43

    asyncio.run(scenario())
