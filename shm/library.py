"""Scene library: preset slots, timed schedule entries and runtime-disabled devices, kept in one JSON file.

Preset slots and schedule limits are program features; the scenes and devices come from the setup config.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from shm.config import Setup

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "data" / "shm"
PRESET_SLOTS = 8
MAX_SCHEDULE = 6
NAME_LENGTH = 12
_NAME = re.compile(r"^[A-Z0-9 .\-]*$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
STRIP_FIELDS = ("power", "hue", "saturation", "brightness", "effect", "velocity")
ZIGBEE_FIELDS = ("power", "hue", "saturation", "brightness", "active")


def normalize_name(name: Any) -> str | None:
    if name is None:
        return None
    if not isinstance(name, str):
        raise ValueError("name must be text")
    name = " ".join(name.upper().split())
    if len(name) > NAME_LENGTH or not _NAME.match(name):
        raise ValueError(f"name: up to {NAME_LENGTH} of A–Z, 0–9, space, . and -")
    return name or None


def check_slot(slot: int) -> int:
    if type(slot) is not int or not 1 <= slot <= PRESET_SLOTS:
        raise ValueError(f"slot must be 1–{PRESET_SLOTS}")
    return slot


def normalize_entry(raw: Any, slots: int = PRESET_SLOTS) -> dict[str, Any]:
    """Validate a schedule entry (without its id)."""
    if not isinstance(raw, dict):
        raise ValueError("entry must be an object")
    unknown = set(raw) - {"id", "time", "days", "action", "enabled"}
    if unknown:
        raise ValueError(f"unknown field {sorted(unknown)[0]}")
    time = raw.get("time")
    if not isinstance(time, str) or not _TIME.match(time):
        raise ValueError("time must be HH:MM")
    days = raw.get("days")
    if not isinstance(days, list) or not days or any(type(day) is not int or not 0 <= day <= 6 for day in days):
        raise ValueError("days must be a non-empty list of 0–6 (Monday is 0)")
    if len(set(days)) != len(days):
        raise ValueError("duplicate day")
    action = raw.get("action")
    if action == {"power": False}:
        action = {"power": False}
    elif isinstance(action, dict) and set(action) == {"preset"}:
        action = {"preset": check_slot(action["preset"])}
    else:
        raise ValueError('action must be {"preset": slot} or {"power": false}')
    enabled = raw.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("enabled must be boolean")
    return {"time": time, "days": sorted(days), "action": action, "enabled": enabled}


def due_entries(schedule: dict[str, list[dict[str, Any]]], now: datetime, fired: set[str]) -> list[tuple[str, dict[str, Any]]]:
    """Entries to run at `now` (local time), each at most once per minute; marks them in `fired`."""
    minute = now.strftime("%H:%M")
    due = []
    for zone_id, entries in schedule.items():
        for entry in entries:
            key = f"{entry['id']}@{now:%Y-%m-%d} {minute}"
            if entry["enabled"] and entry["time"] == minute and now.weekday() in entry["days"] and key not in fired:
                fired.add(key)
                due.append((zone_id, entry))
    return due


@dataclass
class Library:
    setup: Setup
    path: Path | None = None
    presets: dict[str, dict[int, dict[str, Any]]] = field(default_factory=dict)
    schedule: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    disabled: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def open(cls, setup: Setup, directory: str | os.PathLike[str] | None = None) -> "Library":
        """Load the library, dropping scenes and devices that are no longer in the setup."""
        path = Path(directory or os.getenv("SHM_DATA") or DEFAULT_DIR) / "library.json"
        library = cls(setup, path)
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            return library
        scenes = {scene.id: scene for scene in setup.scenes}
        for zone_id, slots in (data.get("presets") or {}).items():
            if zone_id in scenes:
                library.presets[zone_id] = {int(slot): preset for slot, preset in slots.items() if 1 <= int(slot) <= PRESET_SLOTS}
        for zone_id, entries in (data.get("schedule") or {}).items():
            if zone_id in scenes:
                library.schedule[zone_id] = [{"id": entry["id"], **normalize_entry(entry)} for entry in entries][:MAX_SCHEDULE]
        for zone_id, devices in (data.get("disabled") or {}).items():
            if zone_id in scenes and scenes[zone_id].kind == "zigbee":
                kept = [device for device in scenes[zone_id].devices if device in devices]
                if kept:
                    library.disabled[zone_id] = kept
        return library

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({
            "presets": {zone: {str(slot): preset for slot, preset in sorted(slots.items())} for zone, slots in self.presets.items()},
            "schedule": self.schedule,
            "disabled": self.disabled,
        }, indent=2))
        os.replace(temporary, self.path)

    def public(self) -> dict[str, Any]:
        return {
            "slots": PRESET_SLOTS,
            "presets": {zone: {str(slot): preset for slot, preset in sorted(slots.items())} for zone, slots in self.presets.items() if slots},
            "schedule": {zone: entries for zone, entries in self.schedule.items() if entries},
        }

    # Presets

    def store(self, zone_id: str, slot: int, state: dict[str, Any], name: Any = None) -> dict[str, Any]:
        """Snapshot the scene's parameters into a slot."""
        check_slot(slot)
        fields = STRIP_FIELDS if self.setup.scene(zone_id).kind == "strip" else ZIGBEE_FIELDS
        preset = {"name": normalize_name(name), "state": {key: state[key] for key in fields}}
        self.presets.setdefault(zone_id, {})[slot] = preset
        self.save()
        return preset

    def preset(self, zone_id: str, slot: int) -> dict[str, Any] | None:
        return self.presets.get(zone_id, {}).get(check_slot(slot))

    def clear(self, zone_id: str, slot: int) -> None:
        if self.presets.get(zone_id, {}).pop(check_slot(slot), None) is None:
            raise KeyError(slot)
        self.save()

    # Schedule

    def add_entry(self, zone_id: str, raw: Any) -> dict[str, Any]:
        entries = self.schedule.setdefault(zone_id, [])
        if len(entries) >= MAX_SCHEDULE:
            raise ValueError(f"at most {MAX_SCHEDULE} entries per scene")
        entry = {"id": uuid.uuid4().hex[:8], **normalize_entry(raw)}
        entries.append(entry)
        entries.sort(key=lambda item: item["time"])
        self.save()
        return entry

    def update_entry(self, zone_id: str, entry_id: str, raw: Any) -> dict[str, Any]:
        entries = self.schedule.get(zone_id, [])
        for index, entry in enumerate(entries):
            if entry["id"] == entry_id:
                updated = {"id": entry_id, **normalize_entry(raw)}
                entries[index] = updated
                entries.sort(key=lambda item: item["time"])
                self.save()
                return updated
        raise KeyError(entry_id)

    def remove_entry(self, zone_id: str, entry_id: str) -> None:
        entries = self.schedule.get(zone_id, [])
        kept = [entry for entry in entries if entry["id"] != entry_id]
        if len(kept) == len(entries):
            raise KeyError(entry_id)
        self.schedule[zone_id] = kept
        self.save()

    # Disabled devices

    def set_disabled(self, zone_id: str, devices: list[str]) -> None:
        if devices:
            self.disabled[zone_id] = list(devices)
        else:
            self.disabled.pop(zone_id, None)
        self.save()
