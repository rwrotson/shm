from typing import Any

from fastapi import APIRouter, Response

from app.api.deps import ControllerDep
from app.api.models import SceneState
from app.devices.zones import ZonePatch

router = APIRouter()


@router.patch(
    "/zones/{zone_id}",
    response_model=None,
    responses={
        200: {
            "model": SceneState,
            "headers": {"X-SHM-Instance-ID": {"schema": {"type": "string"}}},
        },
    },
)
async def patch_zone(
    zone_id: str,
    patch: ZonePatch,
    controller: ControllerDep,
    response: Response,
) -> dict[str, Any]:
    """Change a scene's parameters and return its state."""
    state = await controller.patch(zone_id, patch)
    response.headers["X-SHM-Instance-ID"] = controller.instance_id
    return state.json()
