from typing import Annotated, Any

from fastapi import APIRouter, Header

from shm.api.deps import MUTATION_RESPONSES, MutationControllerDep
from shm.api.models import ScheduleEntry, ScheduleEntryInput

router = APIRouter(prefix="/zones/{zone_id}/schedule", responses=MUTATION_RESPONSES)


@router.post(
    "",
    response_model=None,
    responses={
        200: {"model": ScheduleEntry},
        409: {
            **MUTATION_RESPONSES[409],
            "description": "API instance changed or create key was reused with different fields",
        },
    },
)
async def add_entry(
    zone_id: str,
    entry: ScheduleEntryInput,
    controller: MutationControllerDep,
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", min_length=1, max_length=128),
    ] = None,
) -> dict[str, Any]:
    """Add a schedule entry, or return the existing entry for a matching create retry."""
    return await controller.add_entry(zone_id, entry.model_dump(), idempotency_key)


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
