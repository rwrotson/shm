from typing import Any

from fastapi import APIRouter, Response

from shm.api.deps import RuntimeDep
from shm.api.models import SetupConfig

router = APIRouter()


@router.get(
    "/config",
    response_model=None,
    responses={
        200: {
            "model": SetupConfig,
            "headers": {"X-SHM-Instance-ID": {"schema": {"type": "string"}}},
        },
    },
)
async def get_config(runtime: RuntimeDep, response: Response) -> dict[str, Any]:
    """Return the scenes and power supply the panel draws."""
    response.headers["X-SHM-Instance-ID"] = runtime.controller.instance_id
    return runtime.setup.public()
