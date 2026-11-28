from typing import Any

from fastapi import APIRouter

from app.api.deps import SetupDep

router = APIRouter()


@router.get("/config")
async def get_config(setup: SetupDep) -> dict[str, Any]:
    """Return the scenes and power supply the panel draws."""
    return setup.public()
