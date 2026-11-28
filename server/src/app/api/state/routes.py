from typing import Any

from fastapi import APIRouter

from app.api.deps import ControllerDep

router = APIRouter()


@router.get("/state")
async def get_state(controller: ControllerDep) -> dict[str, Any]:
    """Return every scene's state, the library and the MQTT status."""
    return controller.message()
