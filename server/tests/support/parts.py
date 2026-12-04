"""Write scene changes the way tests did before subscenes: part fields go to part 1."""

from typing import Any

from shm.devices.zones import PART_FIELDS, ZonePatch, ZoneState, apply_patch


def split(values: dict[str, Any], key: int | str) -> dict[str, Any]:
    """Move the part fields of a flat change into `parts` under `key`."""
    rest = {name: value for name, value in values.items() if name not in PART_FIELDS}
    part = {name: value for name, value in values.items() if name in PART_FIELDS}
    return {**rest, "parts": {key: part}} if part else rest


def body(**values: Any) -> dict[str, Any]:
    """Return a PATCH body with the part fields in part 1."""
    return split(values, "1")


def zone_patch(**values: Any) -> ZonePatch:
    """Return a ZonePatch with the part fields in part 1."""
    return ZonePatch.model_validate(body(**values))


def apply_part1(state: ZoneState, values: dict[str, Any]) -> None:
    """Apply a flat change, with the part fields to part 1."""
    apply_patch(state, split(values, 0))
