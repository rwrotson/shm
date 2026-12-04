import asyncio
import json

from shm.runtime import Runtime
from tests.support.parts import zone_patch


def test_patch_coalesces_updates_for_a_blocked_subscriber(runtime: Runtime) -> None:
    controller = runtime.controller

    async def scenario() -> None:
        slow = controller.panels.subscribe()
        healthy = controller.panels.subscribe()
        in_flight = slow.get_nowait()
        healthy.get_nowait()
        assert json.loads(in_flight)["zones"]["strip_a"]["power"] is False
        for hue in (90, 180, 270):
            await asyncio.wait_for(controller.patch("strip_a", zone_patch(power=True, hue=hue)), 1)
            assert json.loads(healthy.get_nowait())["zones"]["strip_a"]["parts"][0]["hue"] == hue

        assert json.loads(slow.get_nowait())["zones"]["strip_a"]["parts"][0]["hue"] == 270
        assert slow.empty()

    asyncio.run(scenario())
