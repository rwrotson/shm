from typing import Any

from fastapi import APIRouter

from shm.api.deps import MUTATION_RESPONSES, MutationPresetsDep
from shm.api.models import PresetResponse, SceneState
from shm.api.presets.models import PresetSave

router = APIRouter(prefix="/zones/{zone_id}/presets", responses=MUTATION_RESPONSES)


@router.put("/{slot}", response_model=None, responses={200: {"model": PresetResponse}})
async def save_preset(
    zone_id: str,
    slot: int,
    body: PresetSave,
    presets: MutationPresetsDep,
) -> dict[str, Any]:
    """Store the scene's parameters in a slot."""
    return await presets.save(zone_id, slot, body.name)


@router.delete("/{slot}", status_code=204)
async def clear_preset(zone_id: str, slot: int, presets: MutationPresetsDep) -> None:
    """Delete a preset."""
    await presets.clear(zone_id, slot)


@router.post("/{slot}/load", response_model=None, responses={200: {"model": SceneState}})
async def load_preset(zone_id: str, slot: int, presets: MutationPresetsDep) -> dict[str, Any]:
    """Apply a preset and return the scene's state."""
    return (await presets.load(zone_id, slot)).json()
