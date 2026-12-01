from typing import Any

from fastapi import APIRouter

from app.api.deps import ControllerDep
from app.api.models import ScheduleEntry

router = APIRouter(prefix="/zones/{zone_id}/schedule")


@router.post("", response_model=None, responses={200: {"model": ScheduleEntry}})
async def add_entry(
    zone_id: str,
    entry: dict[str, Any],
    controller: ControllerDep,
) -> dict[str, Any]:
    """Add a schedule entry; the library validates it."""
    return await controller.add_entry(zone_id, entry)


@router.put("/{entry_id}", response_model=None, responses={200: {"model": ScheduleEntry}})
async def update_entry(
    zone_id: str,
    entry_id: str,
    entry: dict[str, Any],
    controller: ControllerDep,
) -> dict[str, Any]:
    """Replace a schedule entry."""
    return await controller.update_entry(zone_id, entry_id, entry)


@router.delete("/{entry_id}", status_code=204)
async def remove_entry(zone_id: str, entry_id: str, controller: ControllerDep) -> None:
    """Delete a schedule entry."""
    await controller.remove_entry(zone_id, entry_id)
