from typing import Any

from fastapi import APIRouter

from shm.api.deps import ControllerDep
from shm.api.models import StateResponse

router = APIRouter()


@router.get("/state", response_model=None, responses={200: {"model": StateResponse}})
async def get_state(controller: ControllerDep) -> dict[str, Any]:
    """Return every scene's state, the library and the MQTT status."""
    return controller.message()
