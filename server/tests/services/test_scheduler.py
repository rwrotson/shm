import asyncio
from datetime import datetime

from app.runtime import Runtime


def test_due_entries_load_presets_or_switch_off(runtime: Runtime) -> None:
    controller = runtime.controller
    library = runtime.library
    controller.zones["strip_a"].hue = 123
    library.store("strip_a", 1, {**controller.zones["strip_a"].json(), "power": True})
    library.add_entry("strip_a", {"time": "07:30", "days": [0], "action": {"preset": 1}})
    library.add_entry("strip_b", {"time": "07:30", "days": [0], "action": {"power": False}})
    library.add_entry("zigbee_a", {"time": "07:30", "days": [0], "action": {"preset": 5}})
    controller.zones["strip_b"].power = True

    asyncio.run(runtime.scheduler.run_due(datetime(2026, 10, 5, 7, 30)))
    zones = controller.zones
    assert (zones["strip_a"].power, zones["strip_a"].hue, zones["strip_a"].preset) == (True, 123, 1)
    assert zones["strip_b"].power is False
    assert zones["zigbee_a"].error == "TIME 07:30: Empty slot"


def test_now_uses_the_configured_time_zone(runtime: Runtime) -> None:
    runtime.scheduler.tz = "Europe/Berlin"
    assert str(runtime.scheduler.now().tzinfo) == "Europe/Berlin"
    runtime.scheduler.tz = None
    assert runtime.scheduler.now().tzinfo is None
