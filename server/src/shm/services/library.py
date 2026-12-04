# Scene library: preset slots, timed schedule entries and runtime-disabled devices, kept in one
# JSON file. Preset slots and schedule limits are program features; the scenes and devices come
# from the setup config.

import json
import os
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from shm.core.config import ConfigError, Setup
from shm.core.errors import (
    IdempotencyConflictError,
    InvalidInputError,
    LibraryWriteError,
    NotFoundError,
)
from shm.core.files import atomic_write_json
from shm.core.logs import get_logger
from shm.devices.zones import LAMP_FIELDS, PART_FIELDS
from shm.services.library_models import (
    NAME_LENGTH,
    PRESET_SLOTS,
    Creation,
    Preset,
    ScheduleEntry,
    check_slot,
    normalize_entry,
    normalize_name,
)

log = get_logger(__name__)

MAX_SCHEDULE = 6


def due_entries(
    schedule: dict[str, list[ScheduleEntry]],
    now: datetime,
) -> list[tuple[str, ScheduleEntry]]:
    """Return enabled entries matching `now` (local time)."""
    minute = now.strftime("%H:%M")
    due = []
    seen: set[str] = set()
    for zone_id, entries in schedule.items():
        for entry in entries:
            if (
                entry.fields.enabled
                and entry.canonical_time == minute
                and now.weekday() in entry.fields.days
                and entry.id not in seen
            ):
                seen.add(entry.id)
                due.append((zone_id, entry))
    return due


@dataclass
class Library:
    """Presets, schedule, disabled devices and their waiting OFFs, saved on each change."""

    setup: Setup
    path: Path | None = None
    presets: dict[str, dict[int, Preset]] = field(default_factory=dict)
    schedule: dict[str, list[ScheduleEntry]] = field(default_factory=dict)
    disabled: dict[str, list[str]] = field(default_factory=dict)
    pending_off: dict[str, list[str]] = field(default_factory=dict)
    # Zigbee2MQTT groups of deleted scenes still waiting for `group/remove`.
    dropped_groups: list[str] = field(default_factory=list)

    @classmethod
    def open(cls, setup: Setup, directory: str | os.PathLike[str]) -> Self:
        """Load the library, dropping scenes and devices that are no longer in the setup."""
        path = Path(directory) / "library.json"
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
                    int(slot): Preset.from_json(preset)
                    for slot, preset in slots.items()
                    if 1 <= int(slot) <= PRESET_SLOTS
                }
        for zone_id, entries in (data.get("schedule") or {}).items():
            if zone_id in scenes:
                self.schedule[zone_id] = [ScheduleEntry.from_json(entry) for entry in entries][
                    :MAX_SCHEDULE
                ]
        self._load_disabled(data.get("disabled") or {}, data.get("pending_off") or {})
        dropped = data.get("dropped_groups") or []
        if not isinstance(dropped, list) or not all(isinstance(name, str) for name in dropped):
            raise InvalidInputError("dropped_groups must be a list of strings")
        self.dropped_groups = sorted(set(dropped))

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
        data = {
            "presets": {
                zone: {str(slot): preset.to_json() for slot, preset in sorted(slots.items())}
                for zone, slots in self.presets.items()
            },
            "schedule": {
                zone: [entry.to_json() for entry in entries]
                for zone, entries in self.schedule.items()
            },
            "disabled": self.disabled,
            "pending_off": self.pending_off,
            "dropped_groups": self.dropped_groups,
        }
        try:
            atomic_write_json(self.path, data)
        except OSError as error:
            log.exception("Failed to save scene library")
            raise LibraryWriteError("Could not save the scene library") from error

    def _save_presets(self, zone_id: str, slots: dict[int, Preset]) -> None:
        presets = {**self.presets, zone_id: slots}
        replace(self, presets=presets).save()
        self.presets = presets

    def _save_schedule(self, zone_id: str, entries: list[ScheduleEntry]) -> None:
        schedule = {**self.schedule, zone_id: entries}
        replace(self, schedule=schedule).save()
        self.schedule = schedule

    def public(self) -> dict[str, Any]:
        """Return what the panel needs: slots, presets and schedule."""
        return {
            "slots": PRESET_SLOTS,
            "max_schedule": MAX_SCHEDULE,
            "name_length": NAME_LENGTH,
            "presets": {
                zone: {
                    str(slot): preset.public(self.setup.scene(zone).devices)
                    for slot, preset in sorted(slots.items())
                }
                for zone, slots in self.presets.items()
                if slots
            },
            "schedule": {
                zone: [entry.public() for entry in entries]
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
        """Snapshot the scene into a slot: its power and each device's effective values.

        A Zigbee lamp keeps its part's values with its own on top; a strip keeps its part's values
        with effect and Velocity. Disabled and unlit devices are saved too; a Zigbee
        scene also keeps its MASK (`active`).
        """
        check_slot(slot)
        scene = self.setup.scene(zone_id)
        fields = PART_FIELDS if scene.kind == "strip" else LAMP_FIELDS
        lamps = state.get("lamps") or {}
        devices: dict[str, dict[str, Any]] = {}
        for members, part in zip(scene.parts, state["parts"], strict=True):
            for device in members:
                values = {key: part[key] for key in fields}
                values.update(lamps.get(device, {}))
                devices[device] = values
        saved = {device: devices[device] for device in scene.devices}
        content: dict[str, Any] = {"power": state["power"], "devices": saved}
        if scene.kind == "zigbee":
            content["active"] = list(state["active"])
        preset = Preset(normalize_name(name), content)
        slots = {**self.presets.get(zone_id, {}), slot: preset}
        self._save_presets(zone_id, slots)
        return preset.public(scene.devices)

    def preset(self, zone_id: str, slot: int) -> Preset | None:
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
                creation = entry.creation
                if creation is None or creation.key != key:
                    continue
                if creation.input != fields:
                    raise IdempotencyConflictError(
                        "Idempotency-Key already used for a different entry",
                    )
                return entry.public(), False
        if len(entries) >= MAX_SCHEDULE:
            raise InvalidInputError(f"at most {MAX_SCHEDULE} entries per scene")
        if fields is None:
            fields = normalize_entry(raw)
        creation = None if key is None else Creation(key, fields)
        added = ScheduleEntry(uuid.uuid4().hex[:8], fields, creation)
        entries.append(added)
        entries.sort(key=lambda item: item.canonical_time)
        self._save_schedule(zone_id, entries)
        return added.public(), True

    def update_entry(self, zone_id: str, entry_id: str, raw: object) -> dict[str, Any]:
        """Replace a schedule entry; NotFoundError when there is none with this id."""
        entries = self.schedule.get(zone_id, []).copy()
        for index, entry in enumerate(entries):
            if entry.id == entry_id:
                updated = replace(entry, fields=normalize_entry(raw))
                entries[index] = updated
                entries.sort(key=lambda item: item.canonical_time)
                self._save_schedule(zone_id, entries)
                return updated.public()
        raise NotFoundError("Unknown entry")

    def remove_entry(self, zone_id: str, entry_id: str) -> None:
        """Delete a schedule entry; NotFoundError when there is none with this id."""
        entries = self.schedule.get(zone_id, [])
        kept = [entry for entry in entries if entry.id != entry_id]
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

    def set_dropped_groups(self, groups: set[str]) -> None:
        """Store the groups waiting for removal (sorted); the write comes before the change."""
        dropped = sorted(groups)
        replace(self, dropped_groups=dropped).save()
        self.dropped_groups = dropped
