# Typed scene library records. Each record reads and writes the library.json shape, and the
# parsers raise the same InvalidInputError texts the API returns.

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Self

from shm.core.errors import InvalidInputError

PRESET_SLOTS = 8
# The values a preset keeps per device (strips also keep the last two).
PRESET_VALUE_FIELDS = ("hue", "saturation", "brightness", "effect", "velocity")
NAME_LENGTH = 12
_NAME = re.compile(r"^[A-Z0-9 .\-]*$")
SCHEDULE_TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_TIME = re.compile(SCHEDULE_TIME_PATTERN)
# Keep entries accepted by the former write validation readable without changing their times.
_STORED_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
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


def _is_map_of_dicts(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(key, str) and isinstance(item, dict) for key, item in value.items()
    )


def _check_state(state: object) -> None:
    """Require the stored preset shape that Preset.public reads; values are checked on load."""
    if not isinstance(state, dict):
        raise InvalidInputError("preset state must be an object")
    if type(state.get("power")) is not bool:
        raise InvalidInputError("preset power must be boolean")
    key = "lamps" if "devices" not in state else "devices"
    if (key in state or key == "devices") and not _is_map_of_dicts(state.get(key)):
        raise InvalidInputError(f"preset {key} must map device ids to objects")
    active = state.get("active")
    if "active" in state and not (
        isinstance(active, list) and all(isinstance(item, str) for item in active)
    ):
        raise InvalidInputError("preset active must be a list of device ids")


@dataclass(frozen=True)
class Preset:
    """A named scene snapshot. The state stays a dict: legacy effects are checked on load.

    The current format is `{"power", "devices": {<device id>: {hue, saturation, brightness
    [, effect, velocity]}}}`. A legacy preset keeps scene-level values instead (`hue`, `saturation`,
    `brightness`, optional `effect`, `velocity`, `active` and `lamps`) and stays readable until
    the slot is saved again.
    """

    name: str | None
    state: dict[str, Any]

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Self:
        """Read a stored preset."""
        name, state = raw.get("name"), raw["state"]
        if name is not None and not isinstance(name, str):
            raise InvalidInputError("preset name must be text")
        _check_state(state)
        return cls(name, state)

    def to_json(self) -> dict[str, Any]:
        """Return the stored shape."""
        return {"name": self.name, "state": self.state}

    @property
    def legacy(self) -> bool:
        """Whether the preset holds scene-level values instead of values by device."""
        return "devices" not in self.state

    def public(self, devices: Sequence[str]) -> dict[str, Any]:
        """Return the preset as the panel sees it: power and values of each scene device.

        Only devices of the scene are listed, in scene order. A legacy preset is expanded: every
        device gets the scene values, a lamp its legacy own values on top.
        """
        state = self.state
        if self.legacy:
            scene = {key: state[key] for key in PRESET_VALUE_FIELDS if key in state}
            lamps = state.get("lamps") or {}
            values = {device: {**scene, **lamps.get(device, {})} for device in devices}
        else:
            values = {
                device: state["devices"][device] for device in devices if device in state["devices"]
            }
        shown: dict[str, Any] = {"power": state["power"], "devices": values}
        if "active" in state:
            shown["active"] = [device for device in devices if device in state["active"]]
        return {"name": self.name, "state": shown}


@dataclass(frozen=True)
class PresetAction:
    """Load a preset slot."""

    preset: int

    def to_json(self) -> dict[str, Any]:
        """Return the stored shape."""
        return {"preset": self.preset}


@dataclass(frozen=True)
class PowerOffAction:
    """Switch the scene off."""

    def to_json(self) -> dict[str, Any]:
        """Return the stored shape."""
        return {"power": False}


Action = PresetAction | PowerOffAction


def parse_action(action: object) -> Action:
    """Validate a schedule action."""
    if action == {"power": False}:
        return PowerOffAction()
    if isinstance(action, dict) and set(action) == {"preset"}:
        return PresetAction(check_slot(action["preset"]))
    raise InvalidInputError('action must be {"preset": slot} or {"power": false}')


def _days(days: object) -> tuple[int, ...]:
    if (
        not isinstance(days, list)
        or not days
        or any(type(day) is not int or not 0 <= day <= LAST_DAY for day in days)
    ):
        raise InvalidInputError("days must be a non-empty list of 0–6 (Monday is 0)")
    if len(set(days)) != len(days):
        raise InvalidInputError("duplicate day")
    return tuple(sorted(days))


@dataclass(frozen=True)
class EntryFields:
    """What a schedule entry does and when. `time` keeps a legacy stored string as it was."""

    time: str
    days: tuple[int, ...]
    action: Action
    enabled: bool = True

    @classmethod
    def from_json(cls, raw: object, *, stored: bool = False) -> Self:
        """Validate a schedule entry (an id may be present and is ignored)."""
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
        action = parse_action(raw.get("action"))
        enabled = raw.get("enabled", True)
        if type(enabled) is not bool:
            raise InvalidInputError("enabled must be boolean")
        return cls(time, days, action, enabled)

    @property
    def canonical_time(self) -> str:
        """The time as ASCII HH:MM, also for legacy stored values."""
        return f"{int(self.time[:2]):02d}:{int(self.time[3:5]):02d}"

    def to_json(self) -> dict[str, Any]:
        """Return the stored shape, with the original time string."""
        return {
            "time": self.time,
            "days": list(self.days),
            "action": self.action.to_json(),
            "enabled": self.enabled,
        }


def normalize_entry(raw: object, *, stored: bool = False) -> EntryFields:
    """Validate a schedule entry (without its id)."""
    return EntryFields.from_json(raw, stored=stored)


@dataclass(frozen=True)
class Creation:
    """The idempotency key of an entry and the normalized input that created it."""

    key: str
    input: EntryFields

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Self:
        """Read a stored creation record."""
        return cls(raw["key"], EntryFields.from_json(raw["input"], stored=True))

    def to_json(self) -> dict[str, Any]:
        """Return the stored shape."""
        return {"key": self.key, "input": self.input.to_json()}


@dataclass(frozen=True)
class ScheduleEntry:
    """A schedule entry with its id and optional idempotency record."""

    id: str
    fields: EntryFields
    creation: Creation | None = None

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Self:
        """Read a stored entry, accepting the times the former validator accepted."""
        creation = raw.get("creation")
        fields = {key: value for key, value in raw.items() if key != "creation"}
        return cls(
            raw["id"],
            EntryFields.from_json(fields, stored=True),
            None if creation is None else Creation.from_json(creation),
        )

    @property
    def canonical_time(self) -> str:
        """The time as ASCII HH:MM."""
        return self.fields.canonical_time

    def to_json(self) -> dict[str, Any]:
        """Return the stored shape."""
        data = {"id": self.id, **self.fields.to_json()}
        if self.creation is not None:
            data["creation"] = self.creation.to_json()
        return data

    def public(self) -> dict[str, Any]:
        """The entry as the panel sees it: canonical time, no idempotency record."""
        return {"id": self.id, **self.fields.to_json(), "time": self.canonical_time}
