import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from shm.core.config import ConfigError
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.mqtt import SceneSend
from tests.support.setup import FIXTURE


@pytest.mark.parametrize("time", ["07:30", "07:30\n", "0\u0667:3\uff10\n"])
def test_due_entries_load_presets_or_switch_off(runtime: Runtime, time: str) -> None:
    controller = runtime.controller
    library = runtime.library
    controller.zones["strip_a"].parts[0].hue = 123
    library.store("strip_a", 1, {**controller.zones["strip_a"].json(), "power": True})
    library.load(
        {
            "schedule": {
                zone: [{"id": zone, "time": time, "days": [0], "action": action}]
                for zone, action in (
                    ("strip_a", {"preset": 1}),
                    ("strip_b", {"power": False}),
                    ("zigbee_a", {"preset": 5}),
                )
            },
        },
    )
    controller.zones["strip_b"].power = True

    asyncio.run(runtime.scheduler.run_due(datetime(2026, 10, 5, 7, 30)))
    zones = controller.zones
    assert (zones["strip_a"].power, zones["strip_a"].parts[0].hue, zones["strip_a"].preset) == (
        True,
        123,
        1,
    )
    assert zones["strip_b"].power is False
    assert zones["zigbee_a"].error == "TIME 07:30: Empty slot"


def test_unavailable_entries_recover_and_run_once_during_the_scheduled_minute(
    runtime: Runtime,
) -> None:
    controller = runtime.controller
    controller.demo = False
    zigbee = controller.zone("zigbee_a")
    strip = controller.zone("strip_a")
    strip.power = True
    runtime.library.store("zigbee_a", 1, {**zigbee.json(), "power": True})
    runtime.library.add_entry("zigbee_a", {"time": "07:30", "days": [0], "action": {"preset": 1}})
    runtime.library.add_entry("strip_a", {"time": "07:30", "days": [0], "action": {"power": False}})
    now = datetime(2026, 10, 5, 7, 30)

    async def scenario() -> None:
        await runtime.scheduler.run_due(now)
        assert (zigbee.power, strip.power) == (False, True)

        controller.mqtt_connected = True
        await runtime.scheduler.run_due(now.replace(second=15))
        assert (zigbee.power, strip.power) == (False, False)

        zigbee.online = True
        await runtime.scheduler.run_due(now.replace(second=30))
        await runtime.scheduler.run_due(now.replace(second=45))
        assert (zigbee.power, zigbee.preset) == (True, 1)
        assert (zigbee.revision, strip.revision) == (1, 1)

        await runtime.scheduler.run_due(now + timedelta(days=7))
        assert (zigbee.revision, strip.revision) == (2, 2)

    with patch.object(controller.transport, "changed"):
        asyncio.run(scenario())


@pytest.mark.parametrize("clock_repeats", [False, True])
def test_unavailable_entry_expires_with_a_log(
    runtime: Runtime,
    caplog: pytest.LogCaptureFixture,
    *,
    clock_repeats: bool,
) -> None:
    controller = runtime.controller
    controller.demo = False
    scene = controller.zone("strip_a")
    scene.power = True
    entry, _ = runtime.library.add_entry(
        "strip_a",
        {"time": "02:30", "days": [6], "action": {"power": False}},
    )
    now = datetime(2026, 10, 25, 2, 30, tzinfo=ZoneInfo("Europe/Berlin"))

    async def scenario() -> None:
        await runtime.scheduler.run_due(now)
        await runtime.scheduler.run_due(now.replace(second=45))
        assert not caplog.records

        controller.mqtt_connected = True
        recovery = now.replace(fold=1) if clock_repeats else now.replace(minute=31)
        await runtime.scheduler.run_due(recovery)
        await runtime.scheduler.run_due(now.replace(fold=1, second=15))
        assert scene.power
        assert scene.revision == 0

    with patch.object(controller.transport, "changed"):
        asyncio.run(scenario())

    assert caplog.messages == [
        f"Skipped schedule entry {entry['id']} for scene strip_a at 2026-10-25 02:30: "
        "MQTT broker is unavailable",
    ]


def test_permanent_error_is_shown_and_is_terminal_for_the_minute(runtime: Runtime) -> None:
    runtime.library.add_entry("strip_a", {"time": "07:30", "days": [0], "action": {"preset": 1}})
    scene = runtime.controller.zone("strip_a")
    now = datetime(2026, 10, 5, 7, 30)

    async def scenario() -> None:
        await runtime.scheduler.run_due(now)
        assert scene.error == "TIME 07:30: Empty slot"

        runtime.library.store("strip_a", 1, {**scene.json(), "power": True})
        await runtime.scheduler.run_due(now.replace(second=15))
        assert scene.error == "TIME 07:30: Empty slot"
        assert not scene.power

    asyncio.run(scenario())


def test_finished_entries_expire_at_local_midnight(runtime: Runtime) -> None:
    entry, _ = runtime.library.add_entry(
        "strip_a",
        {"time": "00:01", "days": [0], "action": {"power": False}},
    )
    scheduled = datetime(2026, 10, 5, 0, 1, tzinfo=ZoneInfo("Europe/Moscow"))
    key = (scheduled.replace(tzinfo=None), entry["id"])
    scheduler = runtime.scheduler
    midnight = scheduled.replace(minute=0) + timedelta(days=2)

    async def scenario() -> None:
        await scheduler.run_due(scheduled)
        await scheduler.run_due(midnight - timedelta(seconds=15))
        assert scheduler._finished == {key}

        await scheduler.run_due(midnight)
        assert not scheduler._finished

    asyncio.run(scenario())


def test_finished_entries_are_bounded_over_many_days(runtime: Runtime) -> None:
    entry, _ = runtime.library.add_entry(
        "strip_a",
        {"time": "07:30", "days": list(range(7)), "action": {"power": False}},
    )
    scheduler = runtime.scheduler
    start = datetime(2026, 10, 5, 7, 30)

    async def scenario() -> None:
        for day in range(14):
            now = start + timedelta(days=day)
            await scheduler.run_due(now)
            expected = {(now, entry["id"])}
            if day:
                expected.add((now - timedelta(days=1), entry["id"]))
            assert scheduler._finished == expected

    asyncio.run(scenario())
    assert runtime.controller.zone("strip_a").revision == 14


def test_completed_entry_deduplicates_a_repeated_wall_clock_hour(runtime: Runtime) -> None:
    runtime.library.add_entry("strip_a", {"time": "02:30", "days": [6], "action": {"power": False}})
    scheduler = runtime.scheduler
    scene = runtime.controller.zone("strip_a")
    now = datetime(2026, 10, 25, 2, 30, tzinfo=ZoneInfo("Europe/Berlin"))
    repeated = now.replace(fold=1)
    assert repeated.timestamp() - now.timestamp() == 3600

    async def scenario() -> None:
        await scheduler.run_due(now)
        await scheduler.run_due(now.replace(minute=59))
        await scheduler.run_due(repeated.replace(minute=0))
        await scheduler.run_due(repeated)

    asyncio.run(scenario())
    assert scene.revision == 1


def test_pending_send_is_tracked_past_finished_entry_retention(
    runtime: Runtime,
    caplog: pytest.LogCaptureFixture,
) -> None:
    controller = runtime.controller
    controller.demo = False
    controller.mqtt_connected = True
    entry, _ = runtime.library.add_entry(
        "strip_a",
        {"time": "07:30", "days": [0], "action": {"power": False}},
    )
    scheduler = runtime.scheduler
    scheduled = datetime(2026, 10, 5, 7, 30)
    two_days_later = scheduled + timedelta(days=2)
    outcome = SceneSend(revision=1)

    async def scenario() -> None:
        await scheduler.run_due(scheduled)
        await scheduler.run_due(two_days_later)
        assert not caplog.records

        outcome.done = True
        outcome.error = "Publish failed"
        await scheduler.run_due(two_days_later.replace(second=15))
        await scheduler.run_due(two_days_later.replace(second=30))
        assert not scheduler._finished

    with (
        patch.object(controller.transport, "changed"),
        patch.object(controller.transport, "scene_send", return_value=outcome),
    ):
        asyncio.run(scenario())

    assert caplog.messages == [
        f"Skipped schedule entry {entry['id']} for scene strip_a at 2026-10-05 07:30: "
        "Publish failed",
    ]


def test_now_reuses_the_configured_time_zone(runtime: Runtime) -> None:
    env = runtime.env.model_copy(update={"tz": "Europe/Moscow"})
    with patch("shm.runtime.ZoneInfo", wraps=ZoneInfo) as resolve:
        scheduler = Runtime(env, runtime.setup, runtime.library).scheduler
        first = scheduler.now()
        second = scheduler.now()

    resolve.assert_called_once_with("Europe/Moscow")
    assert str(first.tzinfo) == "Europe/Moscow"
    assert first.utcoffset() == timedelta(hours=3)
    assert second.tzinfo is first.tzinfo


def test_now_defaults_to_local_time(runtime: Runtime) -> None:
    assert runtime.scheduler.now().tzinfo is None


@pytest.mark.parametrize("tz", ["Europe/Invalid", "/Europe/Moscow"])
def test_invalid_tz_fails_startup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tz: str) -> None:
    monkeypatch.setenv("SHM_CONFIG", str(FIXTURE))
    monkeypatch.setenv("SHM_DATA", str(tmp_path))
    monkeypatch.setenv("TZ", tz)

    with pytest.raises(ConfigError, match=f"Invalid TZ {tz!r}: expected an IANA time zone name"):
        create_app()
