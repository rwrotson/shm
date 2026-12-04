import json
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from shm.core.config import ConfigError
from shm.core.errors import InvalidInputError, LibraryWriteError, NotFoundError
from shm.devices.zones import initial_zones
from shm.services.library import MAX_SCHEDULE, Library, due_entries
from shm.services.library_models import (
    PRESET_SLOTS,
    ScheduleEntry,
    normalize_entry,
    normalize_name,
)
from tests.support.parts import apply_part1
from tests.support.setup import SETUP


def test_presets_snapshot_each_device_by_kind(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    zones = initial_zones(SETUP)
    apply_part1(zones["strip_b"], {"power": True, "hue": 200.5, "effect": "pulse", "velocity": 70})
    strip = library.store("strip_b", 1, zones["strip_b"].json(), " evening  glow ")
    values = {
        "hue": 200.5,
        "saturation": 100.0,
        "brightness": 60.0,
        "effect": "pulse",
        "velocity": 70,
    }
    assert strip == {
        "name": "EVENING GLOW",
        "state": {"power": True, "devices": {"strip_b_1": values, "strip_b_2": values}},
    }
    apply_part1(zones["zigbee_a"], {"active": ["zigbee_a_2"], "lamps": {"zigbee_a_2": {"hue": 1}}})
    lamps = library.store("zigbee_a", PRESET_SLOTS, zones["zigbee_a"].json())
    assert lamps["name"] is None
    assert set(lamps["state"]) == {"power", "devices", "active"}
    assert lamps["state"]["active"] == ["zigbee_a_2"]
    assert lamps["state"]["devices"]["zigbee_a_2"] == {
        "hue": 1,
        "saturation": 100.0,
        "brightness": 60.0,
    }
    assert lamps["state"]["devices"]["zigbee_a_1"]["hue"] == 30.0


def test_presets_persist_and_unknown_scenes_are_dropped(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    library.store("strip_b", 3, initial_zones(SETUP)["strip_b"].json(), "a")
    library.add_entry("zigbee_b", {"time": "07:30", "days": [0, 1], "action": {"preset": 3}})
    library.set_disabled("zigbee_a", ["zigbee_a_4"])
    data = json.loads((tmp_path / "library.json").read_text())
    del data["pending_off"]  # An older library has no waiting OFFs.
    data["presets"]["gone"] = {"1": {"name": None, "state": {}}}
    data["disabled"]["zigbee_b"] = ["not_a_lamp"]
    (tmp_path / "library.json").write_text(json.dumps(data))

    reopened = Library.open(SETUP, tmp_path)
    stored = reopened.preset("strip_b", 3)
    assert stored is not None
    assert stored.name == "A"
    assert "gone" not in reopened.presets
    assert reopened.schedule["zigbee_b"][0].fields.time == "07:30"
    assert reopened.disabled == {"zigbee_a": ["zigbee_a_4"]}
    assert reopened.pending_off == {}
    assert reopened.public()["presets"] == {
        "strip_b": {"3": stored.public(SETUP.scene("strip_b").devices)},
    }

    reopened.clear("strip_b", 3)
    assert reopened.preset("strip_b", 3) is None
    with pytest.raises(NotFoundError):
        reopened.clear("strip_b", 3)


def test_loading_keeps_pending_offs_only_for_configured_disabled_lamps(tmp_path: Path) -> None:
    data = {
        "disabled": {"zigbee_a": ["zigbee_a_2", "removed_lamp"], "strip_a": ["strip_a_1"]},
        "pending_off": {
            "zigbee_a": ["zigbee_a_1", "zigbee_a_2", "removed_lamp"],
            "strip_a": ["strip_a_1"],
            "removed_scene": ["removed_lamp"],
        },
    }
    (tmp_path / "library.json").write_text(json.dumps(data))
    library = Library.open(SETUP, tmp_path)
    assert library.disabled == library.pending_off == {"zigbee_a": ["zigbee_a_2"]}


@pytest.mark.parametrize("slot", [0, PRESET_SLOTS + 1, True])
def test_slots_are_checked(tmp_path: Path, slot: object) -> None:
    with pytest.raises(InvalidInputError, match="slot"):
        Library.open(SETUP, tmp_path).store(
            "strip_a",
            slot,  # type: ignore[arg-type]  # invalid on purpose
            initial_zones(SETUP)["strip_a"].json(),
        )


@pytest.mark.parametrize("name", ["x" * 13, "Свет", "a_b", 5])
def test_preset_names_are_checked(name: object) -> None:
    with pytest.raises(InvalidInputError, match="name"):
        normalize_name(name)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"time": "24:00", "days": [0], "action": {"power": False}}, "HH:MM"),
        ({"time": "7:30", "days": [0], "action": {"power": False}}, "HH:MM"),
        ({"time": "07:30", "days": [], "action": {"power": False}}, "days"),
        ({"time": "07:30", "days": [7], "action": {"power": False}}, "days"),
        ({"time": "07:30", "days": [1, 1], "action": {"power": False}}, "duplicate"),
        ({"time": "07:30", "days": [1], "action": {"power": True}}, "action"),
        ({"time": "07:30", "days": [1], "action": {"preset": 9}}, "slot"),
        ({"time": "07:30", "days": [1], "action": {"preset": 1}, "repeat": 2}, "unknown"),
    ],
)
def test_schedule_entries_are_validated(entry: dict[str, Any], message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        normalize_entry(entry)


def test_schedule_is_sorted_limited_and_editable(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    late, _ = library.add_entry(
        "strip_a",
        {"time": "22:00", "days": [6], "action": {"power": False}},
    )
    early, _ = library.add_entry(
        "strip_a",
        {"time": "06:00", "days": [0], "action": {"preset": 2}, "enabled": False},
    )
    assert [entry.id for entry in library.schedule["strip_a"]] == [early["id"], late["id"]]
    library.update_entry(
        "strip_a",
        early["id"],
        {"time": "23:00", "days": [0], "action": {"preset": 2}},
    )
    assert [entry.fields.time for entry in library.schedule["strip_a"]] == ["22:00", "23:00"]
    for _ in range(MAX_SCHEDULE - 2):
        library.add_entry("strip_a", {"time": "12:00", "days": [1], "action": {"power": False}})
    with pytest.raises(InvalidInputError, match="at most"):
        library.add_entry("strip_a", {"time": "12:00", "days": [1], "action": {"power": False}})
    library.remove_entry("strip_a", late["id"])
    with pytest.raises(NotFoundError):
        library.update_entry(
            "strip_a",
            late["id"],
            {"time": "12:00", "days": [1], "action": {"power": False}},
        )


def test_legacy_schedule_times_survive_loading_and_later_writes(tmp_path: Path) -> None:
    path = tmp_path / "library.json"
    entries = [
        {"id": "a", "time": "07:30\n", "days": [0], "action": {"power": False}, "enabled": True},
        {"id": "b", "time": "0\u0667:30", "days": [1], "action": {"preset": 1}, "enabled": False},
    ]
    path.write_text(json.dumps({"schedule": {"strip_a": entries}}))

    library = Library.open(SETUP, tmp_path)
    assert [entry.to_json() for entry in library.schedule["strip_a"]] == entries
    assert library.public()["schedule"]["strip_a"] == [
        {**entry, "time": "07:30"} for entry in entries
    ]
    library.add_entry("strip_b", {"time": "08:00", "days": [0], "action": {"power": False}})
    assert json.loads(path.read_text())["schedule"]["strip_a"] == entries
    reopened = Library.open(SETUP, tmp_path)
    assert [entry.to_json() for entry in reopened.schedule["strip_a"]] == entries


def test_due_entries_match_enabled_time_and_weekday() -> None:
    raw = {
        "strip_a": [
            {"id": "a", "time": "07:30", "days": [0], "action": {"preset": 1}, "enabled": True},
        ],
        "zigbee_a": [
            {
                "id": "b",
                "time": "07:30",
                "days": [0, 1],
                "action": {"power": False},
                "enabled": False,
            },
            {"id": "c", "time": "07:30", "days": [1], "action": {"power": False}, "enabled": True},
        ],
    }
    schedule = {
        zone: [ScheduleEntry.from_json(entry) for entry in rows] for zone, rows in raw.items()
    }
    monday = datetime(2026, 10, 5, 7, 30, 10)
    assert [entry.id for _, entry in due_entries(schedule, monday)] == ["a"]
    assert due_entries(schedule, monday.replace(minute=31)) == []
    tuesday = datetime(2026, 10, 6, 7, 30)
    assert [(zone, entry.id) for zone, entry in due_entries(schedule, tuesday)] == [
        ("zigbee_a", "c"),
    ]


@pytest.mark.parametrize("kind", ["preset", "schedule", "disabled"])
def test_failed_replace_preserves_library(tmp_path: Path, kind: str) -> None:
    library = Library.open(SETUP, tmp_path)
    zone = "zigbee_a"
    state = initial_zones(SETUP)[zone].json()
    library.store(zone, 1, state, "old")
    entry, _ = library.add_entry(zone, {"time": "07:30", "days": [0], "action": {"power": False}})
    library.set_disabled(zone, ["zigbee_a_1"])
    path = tmp_path / "library.json"
    before = path.read_bytes()

    def change() -> None:
        match kind:
            case "preset":
                library.store(zone, 1, state, "new")
            case "schedule":
                library.remove_entry(zone, entry["id"])
            case "disabled":
                library.set_disabled(zone, ["zigbee_a_2"])

    with (
        patch("shm.core.files.os.replace", side_effect=OSError("disk unavailable")),
        pytest.raises(LibraryWriteError, match="Could not save"),
    ):
        change()

    assert library == Library.open(SETUP, tmp_path)
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]
    change()
    assert library.public() == Library.open(SETUP, tmp_path).public()
    assert path.read_bytes() != before


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        json.dumps(
            {
                "schedule": {
                    "strip_a": [
                        {"id": "a", "time": "99:99", "days": [0], "action": {"power": False}},
                    ],
                },
            },
        ),
    ],
)
def test_open_rejects_invalid_library_with_config_error(tmp_path: Path, content: str) -> None:
    (tmp_path / "library.json").write_text(content)
    with pytest.raises(ConfigError, match=r"library\.json"):
        Library.open(SETUP, tmp_path)


@pytest.mark.parametrize(
    "preset",
    [
        {"state": {"devices": {}}},
        {"state": {"power": 1, "devices": {}}},
        {"state": {"power": True, "devices": []}},
        {"state": {"power": True, "devices": {"a": 1}}},
        {"state": {"power": True, "devices": {}, "active": "a"}},
        {"state": {"power": True, "lamps": {"a": []}}},
        {"state": {"power": True, "active": [1]}},
        {"state": []},
        {"name": 5, "state": {"power": True, "devices": {}}},
    ],
)
def test_open_rejects_malformed_preset_with_config_error(tmp_path: Path, preset: Any) -> None:
    (tmp_path / "library.json").write_text(json.dumps({"presets": {"strip_a": {"1": preset}}}))
    with pytest.raises(ConfigError, match=r"library\.json"):
        Library.open(SETUP, tmp_path)


def test_open_keeps_valid_current_and_legacy_presets(tmp_path: Path) -> None:
    presets = {
        "1": {"name": "A", "state": {"power": True, "devices": {"strip_a": {"hue": 1}}}},
        "2": {"name": None, "state": {"power": False, "hue": 3, "lamps": {"x": {"hue": 1}}}},
        "3": {"state": {"power": True, "devices": {}, "active": ["x"]}},
    }
    (tmp_path / "library.json").write_text(json.dumps({"presets": {"strip_a": presets}}))
    assert set(Library.open(SETUP, tmp_path).presets["strip_a"]) == {1, 2, 3}


def test_open_rejects_undecodable_library(tmp_path: Path) -> None:
    (tmp_path / "library.json").write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError, match=r"library\.json"):
        Library.open(SETUP, tmp_path)


def test_save_fsyncs_file_and_directory(tmp_path: Path) -> None:
    library = Library.open(SETUP, tmp_path)
    with patch("shm.services.library.os.fsync") as fsync:
        library.save()
    assert fsync.call_count == 2


def test_dropped_groups_are_stored_sorted_and_a_legacy_file_loads(tmp_path: Path) -> None:
    (tmp_path / "library.json").write_text('{"presets": {}}', encoding="utf-8")
    library = Library.open(SETUP, tmp_path)
    assert library.dropped_groups == []
    library.set_dropped_groups({"b", "a"})
    assert json.loads((tmp_path / "library.json").read_text())["dropped_groups"] == ["a", "b"]
    assert Library.open(SETUP, tmp_path).dropped_groups == ["a", "b"]
    with (
        patch("shm.services.library.atomic_write_json", side_effect=OSError),
        pytest.raises(
            LibraryWriteError,
        ),
    ):
        library.set_dropped_groups(set())
    assert library.dropped_groups == ["a", "b"]
