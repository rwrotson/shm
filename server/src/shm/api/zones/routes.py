from typing import Any

from fastapi import APIRouter, Response

from shm.api.deps import INSTANCE_HEADER, MUTATION_RESPONSES, MutationControllerDep
from shm.api.models import SceneState
from shm.devices.zones import ZonePatch

router = APIRouter(responses=MUTATION_RESPONSES)


@router.patch(
    "/zones/{zone_id}",
    response_model=None,
    responses={
        200: {
            "model": SceneState,
            "headers": {INSTANCE_HEADER: {"schema": {"type": "string"}}},
        },
    },
)
async def patch_zone(
    zone_id: str,
    patch: ZonePatch,
    controller: MutationControllerDep,
    response: Response,
) -> dict[str, Any]:
    """Change a scene's parameters and return its state."""
    state = await controller.patch(zone_id, patch)
    response.headers[INSTANCE_HEADER] = controller.panels.instance_id
    return state.json()
