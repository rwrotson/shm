from typing import Any

from pydantic import MISSING, ValidationError

from shm.core.errors import InvalidInputError, NotFoundError
from shm.devices.zones import (
    PART_FIELDS,
    STRIP_ONLY_FIELDS,
    PartPatch,
    ZonePatch,
    ZoneState,
)
from shm.services.controller import Controller
from shm.services.library import Library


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

    @staticmethod
    def _patch(state: ZoneState, saved: dict[str, Any]) -> ZonePatch:
        """Build the scene change of a preset: its scene values go to every part."""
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
