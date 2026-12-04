"""Presets by device: SAVE writes effective values, LOAD maps them onto the current parts."""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from shm.core.env import EnvSettings
from shm.core.errors import InvalidInputError
from shm.devices.zones import ZonePatch
from shm.runtime import Runtime
from shm.services.library import Library
from shm.services.library_models import Preset
from shm.services.setup_editor import edit_scene
from tests.support.setup import SETUP

LAMPS = list(SETUP.scene("zigbee_a").devices)
STRIPS = list(SETUP.scene("strip_b").devices)


def build(tmp_path: Path, **subscenes: list[list[str]]) -> Runtime:
    setup = SETUP
    for scene, parts in subscenes.items():
        setup = edit_scene(setup, scene, {"subscenes": parts})
    return Runtime(
        EnvSettings(shm_demo=True, shm_data=tmp_path),
        setup,
        Library.open(setup, tmp_path),
    )


def patch(runtime: Runtime, zone: str, **values: Any) -> None:
    asyncio.run(runtime.controller.patch(zone, ZonePatch.model_validate(values)))


def save(runtime: Runtime, zone: str, slot: int = 1) -> dict[str, Any]:
    return asyncio.run(runtime.presets.save(zone, slot, None))


def load(runtime: Runtime, zone: str, slot: int = 1) -> None:
    asyncio.run(runtime.presets.load(zone, slot))


def store(runtime: Runtime, zone: str, state: dict[str, Any], slot: int = 1) -> None:
    runtime.library.presets.setdefault(zone, {})[slot] = Preset("T", state)


def values(hue: float, saturation: float = 100.0, brightness: float = 60.0) -> dict[str, float]:
    return {"hue": hue, "saturation": saturation, "brightness": brightness}


def test_save_writes_each_lamps_effective_values(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:2], LAMPS[2:]])
    patch(
        runtime,
        "zigbee_a",
        parts={"1": {"hue": 10.0}, "2": {"hue": 200.0, "brightness": 40.0}},
        lamps={LAMPS[1]: {"saturation": 50.0}, LAMPS[3]: {"hue": 90.0}},
        disabled=[LAMPS[4]],
    )
    saved = save(runtime, "zigbee_a", 3)
    assert saved["state"]["power"] is False
    devices = saved["state"]["devices"]
    assert list(devices) == LAMPS
    assert devices[LAMPS[0]] == values(10.0)
    assert devices[LAMPS[1]] == values(10.0, 50.0)
    assert devices[LAMPS[2]] == values(200.0, 100.0, 40.0)
    assert devices[LAMPS[3]] == values(90.0, 100.0, 40.0)
    # A disabled lamp keeps its values, and nothing but power and devices is stored.
    assert devices[LAMPS[4]] == values(200.0, 100.0, 40.0)
    stored = runtime.library.preset("zigbee_a", 3)
    assert stored is not None
    assert set(stored.state) == {"power", "devices", "active"}
    assert stored.state["active"] == LAMPS[:4]


def test_save_writes_strip_values_with_effect_and_velocity(tmp_path: Path) -> None:
    runtime = build(tmp_path, strip_b=[[STRIPS[0]], [STRIPS[1]]])
    patch(
        runtime,
        "strip_b",
        power=True,
        parts={"1": {"hue": 1.0, "effect": "pulse"}, "2": {"velocity": 80.0}},
    )
    saved = save(runtime, "strip_b")
    assert saved["state"]["power"] is True
    assert saved["state"]["devices"] == {
        STRIPS[0]: {**values(1.0), "effect": "pulse", "velocity": 50.0},
        STRIPS[1]: {**values(30.0), "effect": None, "velocity": 80.0},
    }


def test_load_with_the_same_layout_restores_parts_and_own_values(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:2], LAMPS[2:]])
    zone = runtime.controller.zones["zigbee_a"]
    patch(
        runtime,
        "zigbee_a",
        parts={"1": {"hue": 10.0}, "2": {"hue": 200.0}},
        lamps={LAMPS[1]: {"saturation": 50.0}, LAMPS[3]: {"hue": 90.0, "brightness": 20.0}},
    )
    save(runtime, "zigbee_a")
    patch(runtime, "zigbee_a", parts={"1": {"hue": 1.0}, "2": {"hue": 2.0}}, lamps={})
    load(runtime, "zigbee_a")
    assert [part.hue for part in zone.parts] == [10.0, 200.0]
    assert zone.lamps == {
        LAMPS[1]: {"saturation": 50.0},
        LAMPS[3]: {"hue": 90.0, "brightness": 20.0},
    }
    assert zone.preset == 1


def test_load_creates_own_values_only_for_lamps_that_differ_from_their_part(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:2], LAMPS[2:]])
    zone = runtime.controller.zones["zigbee_a"]
    saved = {
        LAMPS[0]: values(10.0),
        LAMPS[1]: values(10.0),
        LAMPS[2]: values(10.0),
        LAMPS[3]: values(10.0, 50.0),
        LAMPS[4]: values(10.0),
    }
    store(runtime, "zigbee_a", {"power": True, "devices": saved})
    # The saved layout was one part: now lamps 1-2 and 3-5 are separate parts.
    load(runtime, "zigbee_a")
    assert zone.power is True
    assert [part.hue for part in zone.parts] == [10.0, 10.0]
    assert zone.lamps == {LAMPS[3]: {"saturation": 50.0}}

    # A different partition: part 1 holds lamps 1 and 4, so lamp 4's differing values become OWN.
    runtime = build(
        tmp_path / "other",
        zigbee_a=[[LAMPS[0], LAMPS[3]], [LAMPS[1], LAMPS[2], LAMPS[4]]],
    )
    zone = runtime.controller.zones["zigbee_a"]
    store(runtime, "zigbee_a", {"power": False, "devices": saved})
    load(runtime, "zigbee_a")
    assert zone.lamps == {LAMPS[3]: {"saturation": 50.0}}
    assert zone.parts[0].saturation == 100.0


def test_load_takes_each_part_from_its_first_present_device_and_falls_back(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:2], LAMPS[2:4], LAMPS[4:]])
    zone = runtime.controller.zones["zigbee_a"]
    saved = {
        "gone_lamp": values(5.0),
        LAMPS[1]: values(11.0),
        LAMPS[3]: values(33.0, 80.0, 30.0),
        LAMPS[2]: values(33.0, 20.0, 30.0),
    }
    store(runtime, "zigbee_a", {"power": False, "devices": saved})
    patch(runtime, "zigbee_a", lamps={LAMPS[0]: {"hue": 1.0}})
    load(runtime, "zigbee_a")
    # Part 1 uses lamp 2; part 2 uses lamp 3 (first in part order) and lamp 4 becomes OWN;
    # part 3 has no saved lamp and falls back to the first saved lamp of the scene: lamp 2.
    assert [part.hue for part in zone.parts] == [11.0, 33.0, 11.0]
    assert zone.parts[1].saturation == 20.0
    assert zone.lamps == {LAMPS[3]: {"saturation": 80.0}}


def test_load_leaves_parts_alone_when_the_preset_has_no_device_of_the_scene(
    tmp_path: Path,
) -> None:
    runtime = build(tmp_path)
    zone = runtime.controller.zones["zigbee_a"]
    store(runtime, "zigbee_a", {"power": True, "devices": {"gone": values(1.0)}})
    patch(runtime, "zigbee_a", lamps={LAMPS[0]: {"hue": 1.0}}, parts={"1": {"hue": 77.0}})
    load(runtime, "zigbee_a")
    assert (zone.power, zone.parts[0].hue, zone.lamps) == (True, 77.0, {})


def test_strips_load_their_parts_first_strip_without_own_values(tmp_path: Path) -> None:
    runtime = build(tmp_path, strip_b=[[STRIPS[0]], [STRIPS[1]]])
    zone = runtime.controller.zones["strip_b"]
    saved = {
        STRIPS[0]: {**values(10.0), "effect": "chase", "velocity": 20.0},
        STRIPS[1]: {**values(20.0), "effect": None, "velocity": 70.0},
    }
    store(runtime, "strip_b", {"power": True, "devices": saved})
    load(runtime, "strip_b")
    assert [(part.hue, part.effect, part.velocity) for part in zone.parts] == [
        (10.0, "chase", 20.0),
        (20.0, None, 70.0),
    ]
    # Merged into one part, the part takes its first strip's values.
    runtime = build(tmp_path / "one")
    zone = runtime.controller.zones["strip_b"]
    store(runtime, "strip_b", {"power": False, "devices": saved})
    load(runtime, "strip_b")
    assert (zone.parts[0].hue, zone.parts[0].effect) == (10.0, "chase")


def test_save_then_load_round_trips_and_a_bad_device_value_is_rejected(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:3], LAMPS[3:]], strip_b=[[STRIPS[0]], [STRIPS[1]]])
    for zone in ("zigbee_a", "strip_b"):
        state = runtime.controller.zones[zone]
        if zone == "strip_b":
            patch(runtime, zone, parts={"1": {"effect": "rainbow"}, "2": {"hue": 99.0}})
        else:
            patch(runtime, zone, parts={"2": {"hue": 99.0}}, lamps={LAMPS[0]: {"hue": 3.0}})
        before = save(runtime, zone)
        reset = {"parts": {"1": {"hue": 1.0}, "2": {"hue": 2.0}}}
        patch(runtime, zone, **reset, **({"lamps": {}} if zone == "zigbee_a" else {}))
        load(runtime, zone)
        # The values of every device survive, even when OWN values move to other lamps.
        assert save(runtime, zone, 2)["state"] == before["state"]
        assert state.preset == 1

    store(runtime, "zigbee_a", {"power": True, "devices": {LAMPS[0]: values(500.0)}})
    with pytest.raises(InvalidInputError, match=rf"Invalid preset 1: devices\.{LAMPS[0]}\.hue"):
        load(runtime, "zigbee_a")
    store(
        runtime,
        "strip_b",
        {"power": True, "devices": {STRIPS[0]: {**values(1.0), "effect": "x"}}},
    )
    with pytest.raises(InvalidInputError, match="effect"):
        load(runtime, "strip_b")


def test_legacy_presets_apply_scene_values_to_every_part_and_lamps_as_own(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:2], LAMPS[2:]])
    zone = runtime.controller.zones["zigbee_a"]
    legacy = {**values(40.0, 70.0, 30.0), "power": True, "active": [LAMPS[0], "gone", LAMPS[4]]}
    store(runtime, "zigbee_a", {**legacy, "lamps": {LAMPS[1]: {"hue": 5.0}, "gone": {"hue": 1.0}}})
    load(runtime, "zigbee_a")
    assert [(part.hue, part.saturation, part.brightness) for part in zone.parts] == [
        (40.0, 70.0, 30.0),
    ] * 2
    assert zone.lamps == {LAMPS[1]: {"hue": 5.0}}
    assert zone.active == [LAMPS[0], LAMPS[4]]

    # Without lamps, the own values are reset.
    store(runtime, "zigbee_a", legacy)
    load(runtime, "zigbee_a")
    assert zone.lamps == {}

    # The public shape of a legacy preset is expanded by device; saving rewrites the slot.
    store(runtime, "zigbee_a", {**legacy, "lamps": {LAMPS[1]: {"hue": 5.0}}})
    shown = runtime.library.public()["presets"]["zigbee_a"]["1"]["state"]
    assert shown["devices"][LAMPS[0]] == values(40.0, 70.0, 30.0)
    assert shown["devices"][LAMPS[1]] == values(5.0, 70.0, 30.0)
    save(runtime, "zigbee_a")
    stored = runtime.library.preset("zigbee_a", 1)
    assert stored is not None
    assert not stored.legacy
    assert set(stored.state) == {"power", "devices", "active"}


def test_legacy_strip_preset_keeps_its_effect_rules(tmp_path: Path) -> None:
    runtime = build(tmp_path, strip_b=[[STRIPS[0]], [STRIPS[1]]])
    zone = runtime.controller.zones["strip_b"]
    legacy = {**values(40.0), "power": True, "effect": "pulse", "velocity": 10.0}
    store(runtime, "strip_b", legacy)
    load(runtime, "strip_b")
    assert [(part.effect, part.velocity) for part in zone.parts] == [("pulse", 10.0)] * 2
    store(runtime, "strip_b", {**legacy, "effect": "strobe"})
    with pytest.raises(InvalidInputError, match="Invalid preset 1: effect:"):
        load(runtime, "strip_b")


def test_the_scheduler_loads_a_device_preset(tmp_path: Path) -> None:
    runtime = build(tmp_path, zigbee_a=[LAMPS[:2], LAMPS[2:]])
    patch(runtime, "zigbee_a", parts={"1": {"hue": 11.0}, "2": {"hue": 22.0}})
    save(runtime, "zigbee_a")
    patch(runtime, "zigbee_a", parts={"1": {"hue": 1.0}, "2": {"hue": 2.0}})
    runtime.library.add_entry("zigbee_a", {"time": "07:30", "days": [0], "action": {"preset": 1}})
    asyncio.run(runtime.scheduler.run_due(datetime(2026, 10, 5, 7, 30)))
    zone = runtime.controller.zones["zigbee_a"]
    assert ([part.hue for part in zone.parts], zone.preset, zone.error) == ([11.0, 22.0], 1, None)


def test_save_and_load_keep_mask_filtered_to_enabled_lamps(tmp_path: Path) -> None:
    runtime = build(tmp_path)
    zone = runtime.controller.zones["zigbee_a"]
    patch(runtime, "zigbee_a", active=[LAMPS[0], LAMPS[2]])
    assert save(runtime, "zigbee_a")["state"]["active"] == [LAMPS[0], LAMPS[2]]
    patch(runtime, "zigbee_a", active=[LAMPS[4]])
    patch(runtime, "zigbee_a", disabled=[LAMPS[2]])
    load(runtime, "zigbee_a")
    assert zone.active == [LAMPS[0]]
