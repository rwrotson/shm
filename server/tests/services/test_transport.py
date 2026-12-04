import asyncio
from collections.abc import Coroutine
from typing import Any
from unittest.mock import Mock

import paho.mqtt.client as mqtt
import pytest

from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS
from shm.devices.adapters import ZigbeeGroupAdapter, level_command
from shm.devices.zones import ZonePatch
from shm.services.controller import Controller
from shm.services.mqtt import scene_sender
from shm.services.mqtt.connection import RECONNECT_MAX_S, paho_client
from shm.services.pacing import BroadcastWindow, Plan, plan_send
from tests.support.mqtt import FakeMqtt, bridge_group_list, idle, run_live
from tests.support.setup import ADAPTERS, BRIDGE_DEVICE_LIST, group_report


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


def test_paho_client_caps_the_reconnect_backoff() -> None:
    client = paho_client()
    assert RECONNECT_MAX_S == 5
    assert client._reconnect_max_delay == RECONNECT_MAX_S
