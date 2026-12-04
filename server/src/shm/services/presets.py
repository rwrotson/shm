from typing import Any

from pydantic import MISSING, BaseModel, ValidationError

from shm.core.errors import InvalidInputError, NotFoundError
from shm.devices.zones import (
    LAMP_FIELDS,
    PART_FIELDS,
    STRIP_ONLY_FIELDS,
    PartPatch,
    ZonePatch,
    ZoneState,
)
from shm.services.controller import Controller
from shm.services.library import Library


class _SavedDevices(BaseModel):
    """The `devices` of a stored preset, validated like a PATCH of one part each."""

    devices: dict[str, PartPatch]


class PresetService:
    """Save, clear and load the preset slots of each scene."""

    def __init__(self, controller: Controller, library: Library) -> None:
        self.controller = controller
        self.library = library

    async def save(self, zone_id: str, slot: int, name: str | None) -> dict[str, Any]:
        """Store the scene's parameters in a preset slot."""
        state = self.controller.zone(zone_id)
        preset = self.library.store(zone_id, slot, state.json(), name)
        self.controller.panels.broadcast()
        return preset

    async def clear(self, zone_id: str, slot: int) -> None:
        """Delete a preset."""
        state = self.controller.zone(zone_id)
        self.library.clear(zone_id, slot)
        if state.preset == slot:
            state.preset = None
        self.controller.panels.broadcast()

    async def load(self, zone_id: str, slot: int) -> ZoneState:
        """Apply a preset and mark its slot on the scene."""
        state = self.controller.zone(zone_id)
        preset = self.library.preset(zone_id, slot)
        if preset is None:
            raise NotFoundError("Empty slot")
        try:
            patch = self._patch(state, preset.state)
        except ValidationError as error:
            issue = error.errors(include_url=False, include_context=False, include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            detail = f"{field}: {issue['msg']}" if field else issue["msg"]
            raise InvalidInputError(f"Invalid preset {slot}: {detail}") from error
        if patch.active is not MISSING:
            patch.active = [
                device
                for device in patch.active
                if device in state.devices and device not in state.disabled
            ]
        if state.kind == "zigbee":
            # A preset saved before lamp parameters resets them; unconfigured lamps are dropped.
            lamps = {} if patch.lamps is MISSING else patch.lamps
            patch.lamps = {
                device: values for device, values in lamps.items() if device in state.devices
            }
        await self.controller.patch(zone_id, patch)
        state.preset = slot
        self.controller.panels.broadcast()
        return state

    @classmethod
    def _patch(cls, state: ZoneState, saved: dict[str, Any]) -> ZonePatch:
        """Build the scene change of a preset."""
        if "devices" not in saved:
            return cls._legacy_patch(state, saved)
        patch = cls._device_patch(state, saved)
        if state.kind == "zigbee" and "active" in saved:
            patch.active = saved["active"]
        return patch

    @staticmethod
    def _device_patch(state: ZoneState, saved: dict[str, Any]) -> ZonePatch:
        """Build the change of a preset saved by device.

        Each part takes the values of its first device found in the preset. A part with none takes
        those of the preset's first device in scene order; a preset with no device of the scene
        leaves the parts alone. Devices of the preset that left the scene are ignored. In a Zigbee
        scene each other lamp of a part that the preset lists gets its own values for the fields
        that differ from the part's, and the lamp overrides are replaced as a whole. Strips get
        no own values. A Zigbee preset also restores MASK (`active`); `load` filters it to existing,
        enabled lamps.
        """
        devices = {
            device: {
                key: value
                for key in PART_FIELDS
                if (value := getattr(item, key)) is not MISSING
                and (state.kind == "strip" or key not in STRIP_ONLY_FIELDS)
            }
            for device, item in _SavedDevices.model_validate(
                {"devices": saved["devices"]},
            ).devices.items()
            if device in state.devices
        }
        fallback = next((devices[device] for device in state.devices if device in devices), {})
        parts: dict[str, dict[str, Any]] = {}
        lamps: dict[str, dict[str, Any]] = {}
        for number, members in enumerate(state.members(), start=1):
            first = next((device for device in members if device in devices), None)
            values = fallback if first is None else devices[first]
            if values:
                parts[str(number)] = values
            if state.kind != "zigbee" or first is None:
                continue
            for lamp in members:
                own = {
                    key: value
                    for key, value in devices.get(lamp, {}).items()
                    if key in LAMP_FIELDS and values.get(key) != value
                }
                if own:
                    lamps[lamp] = own
        change: dict[str, Any] = {"power": saved["power"]}
        if parts:
            change["parts"] = parts
        if state.kind == "zigbee":
            change["lamps"] = lamps
        return ZonePatch.model_validate(change)

    @staticmethod
    def _legacy_patch(state: ZoneState, saved: dict[str, Any]) -> ZonePatch:
        """Build the change of a legacy preset: its scene values go to every part."""
        rest = dict(saved)
        values = {key: rest.pop(key) for key in PART_FIELDS if key in rest}
        if state.kind != "strip":
            for key in STRIP_ONLY_FIELDS:
                values.pop(key, None)
        part = PartPatch.model_validate(values)
        patch = ZonePatch.model_validate(rest)
        if values:
            patch.parts = {str(number): part for number in range(1, len(state.parts) + 1)}
        return patch
