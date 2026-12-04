from typing import Annotated, Any, cast

from fastapi import Depends, Header, HTTPException, Request, WebSocket

from shm.runtime import Runtime, RuntimeHost
from shm.services.controller import Controller
from shm.services.panels import PanelHub
from shm.services.presets import PresetService
from shm.services.schedule import ScheduleService


async def get_host(request: Request) -> RuntimeHost:
    """Return the application's runtime host."""
    return cast(RuntimeHost, request.app.state.host)


HostDep = Annotated[RuntimeHost, Depends(get_host)]


async def get_runtime(host: HostDep) -> Runtime:
    """Return the current runtime of the application."""
    return host.runtime


async def get_socket_runtime(websocket: WebSocket) -> Runtime:
    """Return the current runtime for a WebSocket connection."""
    return cast(RuntimeHost, websocket.app.state.host).runtime


RuntimeDep = Annotated[Runtime, Depends(get_runtime)]


async def get_controller(runtime: RuntimeDep) -> Controller:
    """Provide the scene controller."""
    return runtime.controller


ControllerDep = Annotated[Controller, Depends(get_controller)]


async def get_panels(runtime: RuntimeDep) -> PanelHub:
    """Provide the panel hub (state messages and WebSocket mailboxes)."""
    return runtime.panels


PanelsDep = Annotated[PanelHub, Depends(get_panels)]


async def get_presets(runtime: RuntimeDep) -> PresetService:
    """Provide the preset service."""
    return runtime.presets


PresetsDep = Annotated[PresetService, Depends(get_presets)]


async def get_schedule(runtime: RuntimeDep) -> ScheduleService:
    """Provide the schedule service."""
    return runtime.schedule


ScheduleDep = Annotated[ScheduleService, Depends(get_schedule)]

INSTANCE_HEADER = "X-SHM-Instance-ID"
MUTATION_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {
        "description": "API instance changed",
        "headers": {INSTANCE_HEADER: {"schema": {"type": "string"}}},
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["detail"],
                    "properties": {"detail": {"type": "string"}},
                },
            },
        },
    },
}


async def check_instance(
    panels: PanelsDep,
    instance_id: Annotated[str | None, Header(alias=INSTANCE_HEADER)] = None,
) -> None:
    """Reject writes addressed to a different API instance."""
    if instance_id is not None and instance_id != panels.instance_id:
        raise HTTPException(
            status_code=409,
            detail="The light server restarted. Try again after the panel resyncs.",
            headers={INSTANCE_HEADER: panels.instance_id},
        )


InstanceCheckDep = Annotated[None, Depends(check_instance)]


async def get_mutation_controller(controller: ControllerDep, _: InstanceCheckDep) -> Controller:
    """Provide the scene controller after the instance check."""
    return controller


async def get_mutation_presets(presets: PresetsDep, _: InstanceCheckDep) -> PresetService:
    """Provide the preset service after the instance check."""
    return presets


async def get_mutation_schedule(schedule: ScheduleDep, _: InstanceCheckDep) -> ScheduleService:
    """Provide the schedule service after the instance check."""
    return schedule


MutationControllerDep = Annotated[Controller, Depends(get_mutation_controller)]
MutationPresetsDep = Annotated[PresetService, Depends(get_mutation_presets)]
MutationScheduleDep = Annotated[ScheduleService, Depends(get_mutation_schedule)]


async def get_mutation_host(host: HostDep, _: InstanceCheckDep) -> RuntimeHost:
    """Provide the runtime host after the instance check."""
    return host


MutationHostDep = Annotated[RuntimeHost, Depends(get_mutation_host)]
