import json
from datetime import datetime
from pathlib import Path

import pytest

from shm.config import load_setup
from shm.domain import (
    apply_patch, build_adapters, initial_zones, normalize_active, normalize_disabled, set_disabled,
)
from shm.library import MAX_SCHEDULE, PRESET_SLOTS, Library, due_entries, normalize_entry, normalize_name

SETUP = load_setup(Path(__file__).parent / "fixtures" / "setup.toml")
ADAPTERS = build_adapters(SETUP)


def test_presets_snapshot_scene_fields_by_kind(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    zones = initial_zones(SETUP)
    apply_patch(zones["strip_a"], {"power": True, "hue": 200.5, "effect": "pulse", "velocity": 70})
    strip = library.store("strip_a", 1, zones["strip_a"].json(), " evening  glow ")
    assert strip == {"name": "EVENING GLOW", "state": {
        "power": True, "hue": 200.5, "saturation": 100.0, "brightness": 60.0, "effect": "pulse", "velocity": 70}}
    apply_patch(zones["zigbee_a"], {"active": ["zigbee_a_2"]})
    lamps = library.store("zigbee_a", PRESET_SLOTS, zones["zigbee_a"].json())
    assert lamps["name"] is None
    assert set(lamps["state"]) == {"power", "hue", "saturation", "brightness", "active"}
    assert lamps["state"]["active"] == ["zigbee_a_2"]


def test_presets_persist_and_unknown_scenes_are_dropped(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    library.store("strip_b", 3, initial_zones(SETUP)["strip_b"].json(), "a")
    library.add_entry("zigbee_b", {"time": "07:30", "days": [0, 1], "action": {"preset": 3}})
    library.set_disabled("zigbee_a", ["zigbee_a_4"])
    data = json.loads((tmp_path / "library.json").read_text())
    data["presets"]["gone"] = {"1": {"name": None, "state": {}}}
    data["disabled"]["zigbee_b"] = ["not_a_lamp"]
    (tmp_path / "library.json").write_text(json.dumps(data))

    reopened = Library.open(SETUP, tmp_path)
    assert reopened.preset("strip_b", 3)["name"] == "A"
    assert "gone" not in reopened.presets
    assert reopened.schedule["zigbee_b"][0]["time"] == "07:30"
    assert reopened.disabled == {"zigbee_a": ["zigbee_a_4"]}
    assert reopened.public()["presets"] == {"strip_b": {"3": reopened.preset("strip_b", 3)}}

    reopened.clear("strip_b", 3)
    assert reopened.preset("strip_b", 3) is None
    with pytest.raises(KeyError):
        reopened.clear("strip_b", 3)


@pytest.mark.parametrize("slot", [0, PRESET_SLOTS + 1, True])
def test_slots_are_checked(tmp_path: Path, slot: object) -> None:
    with pytest.raises(ValueError, match="slot"):
        Library.open(SETUP, tmp_path).store("strip_a", slot, initial_zones(SETUP)["strip_a"].json())


@pytest.mark.parametrize("name", ["x" * 13, "Свет", "a_b", 5])
def test_preset_names_are_checked(name: object) -> None:
    with pytest.raises(ValueError, match="name"):
        normalize_name(name)


@pytest.mark.parametrize(("entry", "message"), [
    ({"time": "24:00", "days": [0], "action": {"power": False}}, "HH:MM"),
    ({"time": "7:30", "days": [0], "action": {"power": False}}, "HH:MM"),
    ({"time": "07:30", "days": [], "action": {"power": False}}, "days"),
    ({"time": "07:30", "days": [7], "action": {"power": False}}, "days"),
    ({"time": "07:30", "days": [1, 1], "action": {"power": False}}, "duplicate"),
    ({"time": "07:30", "days": [1], "action": {"power": True}}, "action"),
    ({"time": "07:30", "days": [1], "action": {"preset": 9}}, "slot"),
    ({"time": "07:30", "days": [1], "action": {"preset": 1}, "repeat": 2}, "unknown"),
])
def test_schedule_entries_are_validated(entry: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        normalize_entry(entry)


def test_schedule_is_sorted_limited_and_editable(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    late = library.add_entry("strip_a", {"time": "22:00", "days": [6], "action": {"power": False}})
    early = library.add_entry("strip_a", {"time": "06:00", "days": [0], "action": {"preset": 2}, "enabled": False})
    assert [entry["id"] for entry in library.schedule["strip_a"]] == [early["id"], late["id"]]
    library.update_entry("strip_a", early["id"], {"time": "23:00", "days": [0], "action": {"preset": 2}})
    assert [entry["time"] for entry in library.schedule["strip_a"]] == ["22:00", "23:00"]
    for _ in range(MAX_SCHEDULE - 2):
        library.add_entry("strip_a", {"time": "12:00", "days": [1], "action": {"power": False}})
    with pytest.raises(ValueError, match="at most"):
        library.add_entry("strip_a", {"time": "12:00", "days": [1], "action": {"power": False}})
    library.remove_entry("strip_a", late["id"])
    with pytest.raises(KeyError):
        library.update_entry("strip_a", late["id"], {"time": "12:00", "days": [1], "action": {"power": False}})


def test_due_entries_run_once_per_minute_on_their_days() -> None:
    schedule = {
        "strip_a": [{"id": "a", "time": "07:30", "days": [0], "action": {"preset": 1}, "enabled": True}],
        "zigbee_a": [
            {"id": "b", "time": "07:30", "days": [0, 1], "action": {"power": False}, "enabled": False},
            {"id": "c", "time": "07:30", "days": [1], "action": {"power": False}, "enabled": True},
        ],
    }
    fired: set[str] = set()
    monday = datetime(2026, 10, 5, 7, 30, 10)
    assert [entry["id"] for _, entry in due_entries(schedule, monday, fired)] == ["a"]
    assert due_entries(schedule, monday.replace(second=55), fired) == []
    assert due_entries(schedule, monday.replace(minute=31), fired) == []
    tuesday = datetime(2026, 10, 6, 7, 30)
    assert [(zone, entry["id"]) for zone, entry in due_entries(schedule, tuesday, fired)] == [("zigbee_a", "c")]
    # The next Monday runs again.
    assert [entry["id"] for _, entry in due_entries(schedule, datetime(2026, 10, 12, 7, 30), fired)] == ["a"]


def test_disabled_lamps_get_no_commands_and_no_group_on() -> None:
    state = initial_zones(SETUP)["zigbee_b"]
    set_disabled(state, normalize_disabled(state, ["zigbee_b_2"]))
    assert state.active == ["zigbee_b_1", "zigbee_b_3"]
    apply_patch(state, {"power": True})
    lit = ADAPTERS["zigbee_b"].payload(state)
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", lit),
        ("zigbee2mqtt/zigbee_b_3/set", lit),
    ]
    apply_patch(state, {"power": False})
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", {"state": "OFF"}),
        ("zigbee2mqtt/zigbee_b_3/set", {"state": "OFF"}),
    ]
    with pytest.raises(ValueError, match="disabled"):
        normalize_active(state, ["zigbee_b_2"])


def test_disabled_devices_are_validated() -> None:
    zones = initial_zones(SETUP)
    assert normalize_disabled(zones["zigbee_a"], ["zigbee_a_5", "zigbee_a_1"]) == ["zigbee_a_1", "zigbee_a_5"]
    for zone_id, devices, message in [
        ("zigbee_a", ["zigbee_b_1"], "Unknown device"),
        ("zigbee_a", ["zigbee_a_1", "zigbee_a_1"], "Duplicate"),
        ("strip_a", ["strip_a_1"], "only be disabled in Zigbee"),
    ]:
        with pytest.raises(ValueError, match=message):
            normalize_disabled(zones[zone_id], devices)


def test_loading_marks_preset_until_the_next_change() -> None:
    state = initial_zones(SETUP)["strip_a"]
    state.preset = 4
    apply_patch(state, {"hue": 10})
    assert state.preset is None
