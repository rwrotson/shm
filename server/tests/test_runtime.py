import asyncio
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from starlette.types import Message
from starlette.websockets import WebSocket

from shm.api.ws import routes as ws_routes
from shm.core.config import SETUP_FILE, ConfigError, load_setup
from shm.core.errors import InvalidInputError, LibraryWriteError
from shm.devices.zones import LampOverride
from shm.runtime import Runtime, RuntimeHost
from shm.services.setup_editor import create_scene, delete_scene, edit_scene
from tests.support.parts import zone_patch
from tests.support.setup import SETUP

# Monday 2026-11-30 07:30.
MONDAY = datetime(2026, 11, 30, 7, 30)


def test_replace_keeps_the_state_of_surviving_scenes(runtime: Runtime, tmp_path: Path) -> None:
    host = RuntimeHost(runtime)

    async def scenario() -> None:
        await host.start()
        controller = runtime.controller
        await controller.patch("strip_a", zone_patch(power=True, hue=200, effect="pulse"))
        await controller.patch(
            "zigbee_a",
            zone_patch(
                power=True,
                saturation=40,
                active=["zigbee_a_1", "zigbee_a_2"],
                lamps={"zigbee_a_2": LampOverride(hue=90), "zigbee_a_5": LampOverride(hue=10)},
            ),
        )
        await controller.patch("zigbee_b", zone_patch(power=True, disabled=["zigbee_b_3"]))
        new_setup = edit_scene(
            delete_scene(SETUP, "zigbee_c"),
            "zigbee_a",
            {"lamps": ["zigbee_a_1", "zigbee_a_2", "zigbee_a_3", "zigbee_a_4", "zigbee_c_1"]},
        )
        replaced = await host.replace(new_setup)
        assert host.runtime is replaced is not runtime
        assert replaced.panels.instance_id != runtime.panels.instance_id
        zones = replaced.controller.zones
        assert set(zones) == {"strip_a", "strip_b", "zigbee_a", "zigbee_b"}
        strip = zones["strip_a"]
        assert (strip.power, strip.parts[0].hue, strip.parts[0].effect, strip.online) == (
            True,
            200,
            "pulse",
            True,
        )
        zigbee = zones["zigbee_a"]
        assert (zigbee.power, zigbee.parts[0].saturation) == (True, 40)
        # The new lamp is lit, the removed lamp's values are gone.
        assert zigbee.active == ["zigbee_a_1", "zigbee_a_2", "zigbee_c_1"]
        assert zigbee.lamps == {"zigbee_a_2": {"hue": 90}}
        assert zones["zigbee_b"].disabled == ["zigbee_b_3"]
        assert zones["zigbee_b"].active == ["zigbee_b_1", "zigbee_b_2"]
        assert zones["strip_b"].power is False
        await host.stop()

    asyncio.run(scenario())
    assert load_setup(None, tmp_path / SETUP_FILE) == host.runtime.setup


def test_replace_keeps_the_preset_marker_only_for_unchanged_devices(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)

    async def scenario() -> None:
        for zone_id in ("zigbee_a", "zigbee_b"):
            runtime.library.store(zone_id, 1, runtime.controller.zone(zone_id).json())
            await runtime.presets.load(zone_id, 1)
        changed = edit_scene(SETUP, "zigbee_b", {"lamps": ["zigbee_b_1"]})
        zones = (await host.replace(changed)).controller.zones
        assert (zones["zigbee_a"].preset, zones["zigbee_b"].preset) == (1, None)

    asyncio.run(scenario())


def test_a_scene_that_changes_kind_starts_fresh(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)

    async def scenario() -> None:
        await runtime.controller.patch("zigbee_c", zone_patch(power=True))
        without = delete_scene(SETUP, "zigbee_c")
        await host.replace(create_scene(without, "Again", "strip", "zigbee_c"))
        assert host.runtime.controller.zones["zigbee_c"].power is False

    asyncio.run(scenario())


def test_replace_drops_the_library_of_a_deleted_scene(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)
    library = runtime.library
    library.store("zigbee_c", 1, runtime.controller.zone("zigbee_c").json())
    library.add_entry("zigbee_c", {"time": "07:30", "days": [0], "action": {"power": False}})
    library.store("zigbee_a", 2, runtime.controller.zone("zigbee_a").json())

    replaced = asyncio.run(host.replace(delete_scene(SETUP, "zigbee_c")))
    assert set(replaced.library.presets) == {"zigbee_a"}
    assert replaced.library.schedule == {}
    assert library.path is not None
    stored = json.loads(library.path.read_text())
    assert set(stored["presets"]) == {"zigbee_a"}
    assert stored["schedule"] == {}

    # A scene created again with the same id gets none of the old library.
    again = asyncio.run(host.replace(create_scene(replaced.setup, "ZB C", "zigbee", "zigbee_c")))
    assert "zigbee_c" not in again.library.presets


def test_replace_keeps_executed_schedule_entries(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)
    runtime.library.add_entry("strip_a", {"time": "07:30", "days": [0], "action": {"power": False}})

    async def scenario() -> None:
        await runtime.controller.patch("strip_a", zone_patch(power=True))
        await runtime.scheduler.run_due(MONDAY)
        assert runtime.controller.zone("strip_a").power is False
        replaced = await host.replace(edit_scene(SETUP, "strip_a", {"name": "Renamed"}))
        await replaced.controller.patch("strip_a", zone_patch(power=True))
        await replaced.scheduler.run_due(MONDAY)
        assert replaced.controller.zone("strip_a").power is True

    asyncio.run(scenario())


def test_replace_skips_an_unchanged_setup_and_a_failed_change(
    runtime: Runtime,
    tmp_path: Path,
) -> None:
    host = RuntimeHost(runtime)

    def invalid(_setup: object) -> object:
        raise InvalidInputError("no")

    assert asyncio.run(host.replace(SETUP)) is runtime
    with pytest.raises(InvalidInputError):
        asyncio.run(host.update(invalid))  # type: ignore[arg-type]
    with (
        patch("shm.core.files.os.replace", side_effect=OSError("disk unavailable")),
        pytest.raises(LibraryWriteError),
    ):
        asyncio.run(host.replace(delete_scene(SETUP, "zigbee_c")))
    assert host.runtime is runtime
    assert not runtime.panels.closed
    assert not (tmp_path / SETUP_FILE).exists()


def test_replace_closes_the_old_panel_sockets(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)

    async def scenario() -> None:
        incoming: asyncio.Queue[Message] = asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        outgoing: asyncio.Queue[Message] = asyncio.Queue()
        websocket = WebSocket({"type": "websocket"}, incoming.get, outgoing.put)
        socket = asyncio.create_task(ws_routes.websocket_state(websocket, runtime))
        assert (await outgoing.get())["type"] == "websocket.accept"
        assert (await outgoing.get())["type"] == "websocket.send"
        await host.replace(delete_scene(SETUP, "zigbee_c"))
        async with asyncio.timeout(1):
            closed = await outgoing.get()
            await socket
        assert closed == {"type": "websocket.close", "code": 1012, "reason": ""}

        # A socket that reaches the old hub after the replacement closes at once.
        late: asyncio.Queue[Message] = asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        websocket = WebSocket({"type": "websocket"}, incoming.get, late.put)
        async with asyncio.timeout(1):
            await ws_routes.websocket_state(websocket, runtime)
        assert [(await late.get())["type"] for _ in range(2)] == [
            "websocket.accept",
            "websocket.close",
        ]

    asyncio.run(scenario())
    sequence = runtime.panels.sequence
    runtime.panels.broadcast()
    assert runtime.panels.sequence == sequence + 1


def test_replace_leaves_everything_when_the_library_cannot_be_opened(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)
    path = runtime.env.data_directory / SETUP_FILE
    new_setup = delete_scene(SETUP, "zigbee_c")

    async def scenario() -> None:
        await host.start()
        before = path.read_bytes() if path.exists() else None
        for error in (ConfigError("bad library"), PermissionError("denied")):
            with (
                patch("shm.runtime.Library.open", side_effect=error),
                pytest.raises(LibraryWriteError),
            ):
                await host.replace(new_setup)
            assert host.runtime is runtime
            assert runtime.setup == SETUP
            assert host.started
            assert runtime.controller.zone("strip_a").online
            assert (path.read_bytes() if path.exists() else None) == before
        await host.stop()

    asyncio.run(scenario())


def test_replace_keeps_the_broadcast_window(runtime: Runtime) -> None:
    host = RuntimeHost(runtime)
    window = runtime.controller.transport.window

    async def scenario() -> None:
        replaced = await host.replace(edit_scene(SETUP, "strip_a", {"name": "Renamed"}))
        assert replaced is not runtime
        assert replaced.controller.transport.window is window

    asyncio.run(scenario())
