from typing import Any

import pytest

from shm.core.errors import InvalidInputError
from shm.services.library_models import (
    Creation,
    EntryFields,
    PowerOffAction,
    Preset,
    PresetAction,
    ScheduleEntry,
)

ENTRY: dict[str, Any] = {
    "time": "07:30",
    "days": [0, 2],
    "action": {"preset": 3},
    "enabled": False,
}


@pytest.mark.parametrize("name", ["EVENING", None])
def test_preset_round_trips(name: str | None) -> None:
    raw = {"name": name, "state": {"power": True, "brightness": 40}}
    assert Preset.from_json(raw).to_json() == raw


@pytest.mark.parametrize("action", [{"preset": 3}, {"power": False}])
def test_entry_round_trips_without_creation(action: dict[str, Any]) -> None:
    raw = {"id": "a", **ENTRY, "action": action}
    entry = ScheduleEntry.from_json(raw)
    assert entry.creation is None
    assert entry.to_json() == raw
    assert isinstance(entry.fields.action, PresetAction | PowerOffAction)


def test_entry_round_trips_with_creation() -> None:
    raw = {"id": "a", **ENTRY, "creation": {"key": "k1", "input": ENTRY}}
    entry = ScheduleEntry.from_json(raw)
    assert entry.creation == Creation("k1", EntryFields.from_json(ENTRY))
    assert entry.to_json() == raw
    assert "creation" not in entry.public()


@pytest.mark.parametrize("time", ["07:30\n", "0\uff17:3\uff10"])
def test_legacy_stored_times_keep_their_text_and_get_a_canonical_form(time: str) -> None:
    raw = {"id": "a", **ENTRY, "time": time}
    entry = ScheduleEntry.from_json(raw)
    assert entry.to_json()["time"] == time
    assert entry.canonical_time == "07:30"
    assert entry.canonical_time.isascii()
    assert entry.public()["time"] == "07:30"
    nested = ScheduleEntry.from_json({**raw, "creation": {"key": "k", "input": raw}})
    assert nested.to_json()["creation"]["input"]["time"] == time


@pytest.mark.parametrize("time", ["07:30\n", "0\uff17:3\uff10"])
def test_new_entries_reject_legacy_times(time: str) -> None:
    with pytest.raises(InvalidInputError, match="time must be HH:MM"):
        EntryFields.from_json({**ENTRY, "time": time})


def test_days_are_sorted_on_read() -> None:
    assert EntryFields.from_json({**ENTRY, "days": [2, 0]}).days == (0, 2)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("x", "entry must be an object"),
        ({**ENTRY, "extra": 1}, "unknown field extra"),
        ({**ENTRY, "days": []}, "days must be a non-empty list of 0–6 \\(Monday is 0\\)"),
        ({**ENTRY, "days": [1, 1]}, "duplicate day"),
        ({**ENTRY, "action": {"preset": 9}}, "slot must be 1–8"),
        ({**ENTRY, "action": {}}, "action must be"),
        ({**ENTRY, "enabled": 1}, "enabled must be boolean"),
    ],
)
def test_parse_errors_keep_their_messages(raw: object, message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        EntryFields.from_json(raw)
