from typing import Any

from fastapi import APIRouter, Response

from shm.api.deps import INSTANCE_HEADER, MUTATION_RESPONSES, MutationHostDep, RuntimeDep
from shm.api.models import DeviceInfo, SetupConfig
from shm.api.setup.models import SceneCreate, SceneEdit, SceneOrder
from shm.runtime import Runtime
from shm.services.setup_editor import create_scene, delete_scene, edit_scene, reorder

router = APIRouter()
setup = APIRouter(prefix="/setup", responses=MUTATION_RESPONSES)

SETUP_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "model": SetupConfig,
        "headers": {INSTANCE_HEADER: {"schema": {"type": "string"}}},
    },
}


def _setup_response(runtime: Runtime, response: Response) -> dict[str, Any]:
    response.headers[INSTANCE_HEADER] = runtime.panels.instance_id
    return runtime.setup.public()


@setup.post("/scenes", response_model=None, responses=SETUP_RESPONSES)
async def add_scene(body: SceneCreate, host: MutationHostDep, response: Response) -> dict[str, Any]:
    """Add an empty scene at the end of the panel and return the new setup."""
    runtime = await host.update(
        lambda current: create_scene(current, body.name, body.kind, body.id),
    )
    return _setup_response(runtime, response)


@setup.patch("/scenes/{scene_id}", response_model=None, responses=SETUP_RESPONSES)
async def change_scene(
    scene_id: str,
    body: SceneEdit,
    host: MutationHostDep,
    response: Response,
) -> dict[str, Any]:
    """Change a scene's name, devices, current limit or power supply feed."""
    changes = body.model_dump(exclude_unset=True)
    runtime = await host.update(lambda current: edit_scene(current, scene_id, changes))
    return _setup_response(runtime, response)


@setup.delete("/scenes/{scene_id}", response_model=None, responses=SETUP_RESPONSES)
async def remove_scene(scene_id: str, host: MutationHostDep, response: Response) -> dict[str, Any]:
    """Delete a scene, its presets and schedule, and return the new setup."""
    runtime = await host.update(lambda current: delete_scene(current, scene_id))
    return _setup_response(runtime, response)


@setup.put("/order", response_model=None, responses=SETUP_RESPONSES)
async def order_scenes(
    body: SceneOrder,
    host: MutationHostDep,
    response: Response,
) -> dict[str, Any]:
    """Put the scenes in a new panel order."""
    runtime = await host.update(lambda current: reorder(current, body.ids))
    return _setup_response(runtime, response)


@router.get(
    "/devices",
    response_model=None,
    responses={
        200: {"model": list[DeviceInfo]},
        503: {"description": "Zigbee bridge is unavailable"},
    },
)
async def list_devices(runtime: RuntimeDep) -> list[dict[str, Any]]:
    """List the Zigbee lights the bridge knows and the scene of each."""
    return runtime.controller.devices()


router.include_router(setup)
