from typing import Any

from fastapi import APIRouter

from shm.api.deps import MUTATION_RESPONSES, MutationControllerDep
from shm.api.models import ScheduleEntry, ScheduleEntryInput

router = APIRouter(prefix="/zones/{zone_id}/schedule", responses=MUTATION_RESPONSES)


@router.post("", response_model=None, responses={200: {"model": ScheduleEntry}})
async def add_entry(
    zone_id: str,
    entry: ScheduleEntryInput,
    controller: MutationControllerDep,
) -> dict[str, Any]:
    """Add a schedule entry."""
    return await controller.add_entry(zone_id, entry.model_dump())


@router.put("/{entry_id}", response_model=None, responses={200: {"model": ScheduleEntry}})
async def update_entry(
    zone_id: str,
    entry_id: str,
    entry: ScheduleEntryInput,
    controller: MutationControllerDep,
) -> dict[str, Any]:
    """Replace a schedule entry."""
    return await controller.update_entry(zone_id, entry_id, entry.model_dump())


@router.delete("/{entry_id}", status_code=204)
async def remove_entry(zone_id: str, entry_id: str, controller: MutationControllerDep) -> None:
    """Delete a schedule entry."""
    await controller.remove_entry(zone_id, entry_id)
