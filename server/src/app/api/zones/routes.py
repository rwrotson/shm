from typing import Any

from fastapi import APIRouter

from app.api.deps import ControllerDep
from app.devices.zones import ZonePatch

router = APIRouter()


@router.patch("/zones/{zone_id}")
async def patch_zone(zone_id: str, patch: ZonePatch, controller: ControllerDep) -> dict[str, Any]:
    """Change a scene's parameters and return its state."""
    return (await controller.patch(zone_id, patch)).json()
