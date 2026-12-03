# Scene library: preset slots, timed schedule entries and runtime-disabled devices, kept in one
# JSON file. Preset slots and schedule limits are program features; the scenes and devices come
# from the setup config.

import json
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from shm.core.config import ConfigError, Setup
from shm.core.env import DEFAULT_DATA_ROOT
from shm.core.errors import (
    IdempotencyConflictError,
    InvalidInputError,
    LibraryWriteError,
    NotFoundError,
)
from shm.core.logs import get_logger

log = get_logger(__name__)

DEFAULT_DIR = DEFAULT_DATA_ROOT / "shm"
PRESET_SLOTS = 8
MAX_SCHEDULE = 6
NAME_LENGTH = 12
_NAME = re.compile(r"^[A-Z0-9 .\-]*$")
SCHEDULE_TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_TIME = re.compile(SCHEDULE_TIME_PATTERN)
# Keep entries accepted by the former write validation readable without changing their times.
_STORED_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
STRIP_FIELDS = ("power", "hue", "saturation", "brightness", "effect", "velocity")
ZIGBEE_FIELDS = ("power", "hue", "saturation", "brightness", "active")
# Weekdays as in datetime.weekday(): Monday is 0.
LAST_DAY = 6


def normalize_name(name: object) -> str | None:
    """Validate a preset name and return it in capitals, or None when empty."""
    if name is None:
        return None
    if not isinstance(name, str):
        raise InvalidInputError("name must be text")
    name = " ".join(name.upper().split())
    if len(name) > NAME_LENGTH or not _NAME.match(name):
        raise InvalidInputError(f"name: up to {NAME_LENGTH} of A–Z, 0–9, space, . and -")
    return name or None


def check_slot(slot: int) -> int:
    """Return a valid preset slot number or raise InvalidInputError."""
    if type(slot) is not int or not 1 <= slot <= PRESET_SLOTS:
        raise InvalidInputError(f"slot must be 1–{PRESET_SLOTS}")
    return slot


def normalize_entry(raw: object, *, stored: bool = False) -> dict[str, Any]:
    """Validate a schedule entry (without its id)."""
    if not isinstance(raw, dict):
        raise InvalidInputError("entry must be an object")
    unknown = set(raw) - {"id", "time", "days", "action", "enabled"}
    if unknown:
        raise InvalidInputError(f"unknown field {min(unknown)}")
    time = raw.get("time")
    if not isinstance(time, str) or not (
        _STORED_TIME.match(time) if stored else _TIME.fullmatch(time)
    ):
        raise InvalidInputError("time must be HH:MM")
    days = _days(raw.get("days"))
    action = _action(raw.get("action"))
    enabled = raw.get("enabled", True)
    if type(enabled) is not bool:
        raise InvalidInputError("enabled must be boolean")
    return {"time": time, "days": sorted(days), "action": action, "enabled": enabled}


def _days(days: object) -> list[int]:
    if (
        not isinstance(days, list)
        or not days
        or any(type(day) is not int or not 0 <= day <= LAST_DAY for day in days)
    ):
        raise InvalidInputError("days must be a non-empty list of 0–6 (Monday is 0)")
    if len(set(days)) != len(days):
        raise InvalidInputError("duplicate day")
    return days


def _action(action: object) -> dict[str, Any]:
    if action == {"power": False}:
        return {"power": False}
    if isinstance(action, dict) and set(action) == {"preset"}:
        return {"preset": check_slot(action["preset"])}
    raise InvalidInputError('action must be {"preset": slot} or {"power": false}')


def _canonical_time(time: str) -> str:
    """Render a validated time, including legacy stored values, as ASCII HH:MM."""
    return f"{int(time[:2]):02d}:{int(time[3:5]):02d}"


def _stored_entry(raw: dict[str, Any]) -> dict[str, Any]:
    fields = raw.copy()
    creation = fields.pop("creation", None)
    entry = {"id": fields["id"], **normalize_entry(fields, stored=True)}
    if creation is not None:
        entry["creation"] = creation
    return entry


def _public_entry(entry: dict[str, Any]) -> dict[str, Any]:
    fields = {key: value for key, value in entry.items() if key != "creation"}
    fields["time"] = _canonical_time(fields["time"])
    return fields


def due_entries(
    schedule: dict[str, list[dict[str, Any]]],
    now: datetime,
) -> list[tuple[str, dict[str, Any]]]:
    """Return enabled entries matching `now` (local time)."""
    minute = now.strftime("%H:%M")
    due = []
    seen: set[str] = set()
    for zone_id, entries in schedule.items():
        for entry in entries:
            if (
                entry["enabled"]
                and _canonical_time(entry["time"]) == minute
                and now.weekday() in entry["days"]
                and entry["id"] not in seen
            ):
                seen.add(entry["id"])
                due.append((zone_id, entry))
    return due


@dataclass
class Library:
    """Presets, schedule, disabled devices and their waiting OFFs, saved on each change."""

    setup: Setup
    path: Path | None = None
    presets: dict[str, dict[int, dict[str, Any]]] = field(default_factory=dict)
    schedule: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    disabled: dict[str, list[str]] = field(default_factory=dict)
    pending_off: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def open(cls, setup: Setup, directory: str | os.PathLike[str] | None = None) -> Self:
        """Load the library, dropping scenes and devices that are no longer in the setup."""
        path = Path(directory or DEFAULT_DIR) / "library.json"
        library = cls(setup, path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            library.load(data)
        except FileNotFoundError:
            return library
        except (InvalidInputError, ValueError, KeyError, TypeError, AttributeError) as error:
            # ValueError covers JSONDecodeError and UnicodeDecodeError.
            raise ConfigError(f"{path}: invalid scene library: {error!r}") from error
        return library

    def load(self, data: dict[str, Any]) -> None:
        """Take the saved data of the scenes and devices that are still in the setup."""
        scenes = {scene.id: scene for scene in self.setup.scenes}
        for zone_id, slots in (data.get("presets") or {}).items():
            if zone_id in scenes:
                self.presets[zone_id] = {
                    int(slot): preset
                    for slot, preset in slots.items()
                    if 1 <= int(slot) <= PRESET_SLOTS
                }
        for zone_id, entries in (data.get("schedule") or {}).items():
            if zone_id in scenes:
                self.schedule[zone_id] = [_stored_entry(entry) for entry in entries][:MAX_SCHEDULE]
        self._load_disabled(data.get("disabled") or {}, data.get("pending_off") or {})

    def _load_disabled(
        self,
        disabled: dict[str, list[str]],
        pending_off: dict[str, list[str]],
    ) -> None:
        for scene in self.setup.scenes:
            if scene.kind != "zigbee" or scene.id not in disabled:
                continue
            kept = [device for device in scene.devices if device in disabled[scene.id]]
            if kept:
                self.disabled[scene.id] = kept
            waiting = pending_off.get(scene.id, [])
            kept_offs = [device for device in kept if device in waiting]
            if kept_offs:
                self.pending_off[scene.id] = kept_offs

    def save(self) -> None:
        """Write the library atomically; a library without a path stays in memory."""
        if self.path is None:
            return
        data = json.dumps(
            {
                "presets": {
                    zone: {str(slot): preset for slot, preset in sorted(slots.items())}
                    for zone, slots in self.presets.items()
                },
                "schedule": self.schedule,
                "disabled": self.disabled,
                "pending_off": self.pending_off,
            },
            indent=2,
        )
        temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with temporary.open("w", encoding="utf-8") as file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
            directory = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as error:
            log.exception("Failed to save scene library")
            raise LibraryWriteError("Could not save the scene library") from error

    def _save_presets(self, zone_id: str, slots: dict[int, dict[str, Any]]) -> None:
        presets = {**self.presets, zone_id: slots}
        replace(self, presets=presets).save()
        self.presets = presets

    def _save_schedule(self, zone_id: str, entries: list[dict[str, Any]]) -> None:
        schedule = {**self.schedule, zone_id: entries}
        replace(self, schedule=schedule).save()
        self.schedule = schedule

    def public(self) -> dict[str, Any]:
        """Return what the panel needs: slots, presets and schedule."""
        return {
            "slots": PRESET_SLOTS,
            "presets": {
                zone: {str(slot): preset for slot, preset in sorted(slots.items())}
                for zone, slots in self.presets.items()
                if slots
            },
            "schedule": {
                zone: [_public_entry(entry) for entry in entries]
                for zone, entries in self.schedule.items()
                if entries
            },
        }

    # Presets

    def store(
        self,
        zone_id: str,
        slot: int,
        state: dict[str, Any],
        name: object = None,
    ) -> dict[str, Any]:
        """Snapshot the scene's parameters into a slot."""
        check_slot(slot)
        fields = STRIP_FIELDS if self.setup.scene(zone_id).kind == "strip" else ZIGBEE_FIELDS
        preset = {"name": normalize_name(name), "state": {key: state[key] for key in fields}}
        slots = {**self.presets.get(zone_id, {}), slot: preset}
        self._save_presets(zone_id, slots)
        return preset

    def preset(self, zone_id: str, slot: int) -> dict[str, Any] | None:
        """Return the preset in a slot, or None when it is empty."""
        return self.presets.get(zone_id, {}).get(check_slot(slot))

    def clear(self, zone_id: str, slot: int) -> None:
        """Delete a preset; NotFoundError when the slot is empty."""
        slots = self.presets.get(zone_id, {}).copy()
        if slots.pop(check_slot(slot), None) is None:
            raise NotFoundError("Empty slot")
        self._save_presets(zone_id, slots)

    # Schedule

    def add_entry(
        self,
        zone_id: str,
        raw: object,
        key: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Return the public entry and whether this call added it."""
        entries = self.schedule.get(zone_id, []).copy()
        fields = normalize_entry(raw) if key is not None else None
        if key is not None:
            for entry in entries:
                creation = entry.get("creation")
                if creation is None or creation["key"] != key:
                    continue
                if creation["input"] != fields:
                    raise IdempotencyConflictError(
                        "Idempotency-Key already used for a different entry",
                    )
                return _public_entry(entry), False
        if len(entries) >= MAX_SCHEDULE:
            raise InvalidInputError(f"at most {MAX_SCHEDULE} entries per scene")
        if fields is None:
            fields = normalize_entry(raw)
        entry = {"id": uuid.uuid4().hex[:8], **fields}
        if key is not None:
            entry["creation"] = {"key": key, "input": fields}
        entries.append(entry)
        entries.sort(key=lambda item: _canonical_time(item["time"]))
        self._save_schedule(zone_id, entries)
        return _public_entry(entry), True

    def update_entry(self, zone_id: str, entry_id: str, raw: object) -> dict[str, Any]:
        """Replace a schedule entry; NotFoundError when there is none with this id."""
        entries = self.schedule.get(zone_id, []).copy()
        for index, entry in enumerate(entries):
            if entry["id"] == entry_id:
                updated = {**entry, **normalize_entry(raw)}
                entries[index] = updated
                entries.sort(key=lambda item: _canonical_time(item["time"]))
                self._save_schedule(zone_id, entries)
                return _public_entry(updated)
        raise NotFoundError("Unknown entry")

    def remove_entry(self, zone_id: str, entry_id: str) -> None:
        """Delete a schedule entry; NotFoundError when there is none with this id."""
        entries = self.schedule.get(zone_id, [])
        kept = [entry for entry in entries if entry["id"] != entry_id]
        if len(kept) == len(entries):
            raise NotFoundError("Unknown entry")
        self._save_schedule(zone_id, kept)

    # Disabled devices

    def set_disabled(
        self,
        zone_id: str,
        devices: list[str],
        *,
        queue_off: bool = True,
    ) -> list[str]:
        """Store disabled devices and their waiting OFFs together. Return the new OFFs."""
        previously_disabled = self.disabled.get(zone_id, [])
        newly_queued = [device for device in devices if device not in previously_disabled]
        if not queue_off:
            newly_queued = []
        waiting = set(self.pending_off.get(zone_id, [])).union(newly_queued)
        disabled = self.disabled.copy()
        pending_off = self.pending_off.copy()
        if devices:
            disabled[zone_id] = list(devices)
        else:
            disabled.pop(zone_id, None)
        kept = [device for device in devices if device in waiting]
        if kept:
            pending_off[zone_id] = kept
        else:
            pending_off.pop(zone_id, None)
        replace(self, disabled=disabled, pending_off=pending_off).save()
        self.disabled = disabled
        self.pending_off = pending_off
        return newly_queued

    def clear_pending_off(self, zone_id: str, device: str) -> None:
        """Remove an OFF after the MQTT client accepts it."""
        pending_off = self.pending_off.copy()
        kept = [lamp for lamp in pending_off[zone_id] if lamp != device]
        if kept:
            pending_off[zone_id] = kept
        else:
            del pending_off[zone_id]
        replace(self, pending_off=pending_off).save()
        self.pending_off = pending_off
