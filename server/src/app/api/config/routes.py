from typing import Any

from fastapi import APIRouter

from app.api.deps import SetupDep
from app.api.models import SetupConfig

router = APIRouter()


@router.get("/config", response_model=None, responses={200: {"model": SetupConfig}})
async def get_config(setup: SetupDep) -> dict[str, Any]:
    """Return the scenes and power supply the panel draws."""
    return setup.public()
