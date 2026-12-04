import asyncio
import json
import logging
import math
import threading
from datetime import datetime
from time import monotonic
from unittest.mock import DEFAULT, Mock, patch

import paho.mqtt.client as mqtt
import pytest

from shm.core.errors import ServiceUnavailableError
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.devices.adapters import ZigbeeGroupAdapter
from shm.devices.zones import ZonePatch
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.controller import Controller
from shm.services.pacing import BroadcastWindow
from shm.services.presets import PresetService
from shm.services.schedule import ScheduleService
from tests.support.mqtt import FakeMqtt, bridge_group_list, idle, run_live, scheduler_for
from tests.support.parts import zone_patch
from tests.support.setup import BRIDGE_DEVICE_LIST, group_report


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
    assert zones["zigbee_a"].parts[0].brightness == 100
    assert zones["zigbee_a"].online is False
    assert zones["zigbee_a"].error == "Bulbs in group: 2/5"
    assert zones["strip_a"].error == "bad"
    assert zones["strip_b"].online is False


def test_patch_needs_mqtt_outside_demo(runtime: Runtime) -> None:
    controller = runtime.controller
    controller.demo = False
    with pytest.raises(ServiceUnavailableError, match="MQTT broker is unavailable"):
        asyncio.run(controller.patch("strip_a", zone_patch(power=True)))
    controller.mqtt_connected = True
    with pytest.raises(ServiceUnavailableError, match="Zigbee group is not ready"):
        asyncio.run(controller.patch("zigbee_a", zone_patch(power=True)))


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
    assert zone.parts[0].brightness == 50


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
            await controller.patch(scene.id, zone_patch(power=False))
        assert scene.error == error

        client.report(BRIDGE_GROUPS, bridge_group_list(controller))
        await asyncio.sleep(0)
        assert scene.online
        assert scene.error == error
        await controller.patch(scene.id, zone_patch(power=False))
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
    saved = scene.json()
    preset = {
        **saved,
        "power": True,
        "parts": [{**saved["parts"][0], "hue": 100, "brightness": 20}],
    }
    controller.library.store(scene.id, 1, preset)
    controller.library.add_entry(scene.id, {"time": "07:30", "days": [0], "action": {"preset": 1}})

    async def scenario() -> None:
        await controller.patch(scene.id, zone_patch(power=True))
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
    caplog.set_level(logging.WARNING)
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
            await controller.patch(scene.id, zone_patch(power=True))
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
        await controller.patch(scene.id, zone_patch(power=False))
        await idle(controller)
        await scheduler.run_due(now)
        await idle(controller)
        await scheduler.run_due(now.replace(second=15))
        assert scene.revision == 2
        assert len(client.published) == 1
        assert not scheduler._waiting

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
        await controller.patch(zone.id, zone_patch(power=True, brightness=80, active=active))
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
        assert zone.parts[0].brightness == 80
        assert zone.preset == (None if republish else 1)
        assert client.published == initial

        await controller.patch(zone.id, zone_patch(power=True))
        await idle(controller)
        assert client.published == (initial * 2 if republish else initial)

    run_live(live, scenario)


async def start_commands_waiting_for_shutdown(
    controller: Controller,
    client: FakeMqtt,
) -> list[asyncio.Task[None]]:
    client.connect()
    client.report("shm/strip/strip_a/state", {"strips": {"strip_a_1": {"brightness": 43}}})
    client.report(BRIDGE_STATE, {"state": "online"})
    client.report(BRIDGE_GROUPS, bridge_group_list(controller))
    client.report(BRIDGE_DEVICES, BRIDGE_DEVICE_LIST)
    await asyncio.sleep(0)
    assert controller.zones["strip_a"].parts[0].brightness == 43
    client.client.subscribe.assert_any_call(BRIDGE_DEVICES)
    assert client.client.subscribe.call_count == len(controller.zones) + 4
    await controller.patch("zigbee_a", zone_patch(power=True))
    await asyncio.sleep(0)
    await controller.patch("zigbee_a", zone_patch(brightness=10))
    await asyncio.sleep(0)
    sender = controller.transport.sender_task("zigbee_a")
    assert sender is not None
    assert not sender.done()
    assert len(client.published) == 1

    client.rc = mqtt.MQTT_ERR_NO_CONN
    await controller.patch("zigbee_a", zone_patch(disabled=["zigbee_a_1"]))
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
            client.report("shm/strip/strip_a/state", {"strips": {"strip_a_1": {"brightness": 99}}})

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
        assert controller.zones["strip_a"].parts[0].brightness == 43
        assert len(client.published) == 2
        client.report("shm/strip/strip_a/state", {"strips": {"strip_a_1": {"brightness": 100}}})
        await asyncio.sleep(0)
        assert controller.zones["strip_a"].parts[0].brightness == 43

    asyncio.run(scenario())


def test_group_reports_keep_values_while_lamps_have_their_own_parameters(
    live: tuple[Controller, FakeMqtt],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, client = live
    monkeypatch.setattr(ZigbeeGroupAdapter, "hold", 0)
    zone = controller.zones["zigbee_a"]

    async def scenario() -> None:
        lamps = {zone.devices[0]: {"hue": 90.0}}
        await controller.patch(zone.id, ZonePatch.model_validate({"power": True, "lamps": lamps}))
        await idle(controller)
        client.report("zigbee2mqtt/group_a", {"state": "OFF", "brightness": 203})
        await asyncio.sleep(0)
        assert (zone.power, zone.parts[0].brightness, zone.online) == (True, 60.0, True)

    run_live(live, scenario)
