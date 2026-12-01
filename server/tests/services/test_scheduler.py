import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from shm.core.config import ConfigError
from shm.main import create_app
from shm.runtime import Runtime
from tests.support.setup import FIXTURE


@pytest.mark.parametrize("time", ["07:30", "07:30\n", "0\u0667:3\uff10\n"])
def test_due_entries_load_presets_or_switch_off(runtime: Runtime, time: str) -> None:
    controller = runtime.controller
    library = runtime.library
    controller.zones["strip_a"].hue = 123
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
    assert (zones["strip_a"].power, zones["strip_a"].hue, zones["strip_a"].preset) == (True, 123, 1)
    assert zones["strip_b"].power is False
    assert zones["zigbee_a"].error == "TIME 07:30: Empty slot"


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
