import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.errors import ShmError
from app.core.logs import get_logger
from app.devices.zones import ZonePatch
from app.services.controller import Controller
from app.services.library import due_entries

log = get_logger(__name__)

INTERVAL_S = 15


class Scheduler:
    """Run the TIME schedule entries of every scene in the server's time zone."""

    def __init__(self, controller: Controller, tz: str | None = None) -> None:
        self.controller = controller

        # TZ names the schedule's time zone (tzdata ships for slim images).
        self.tz = tz

        # Schedule entries already run, by id and minute.
        self._fired: set[str] = set()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Start checking the schedule every 15 s."""
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Cancel the schedule loop and wait for it to finish."""
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def run_due(self, now: datetime) -> None:
        """Run the schedule entries due at `now` (server local time)."""
        controller = self.controller
        for zone_id, entry in due_entries(controller.library.schedule, now, self._fired):
            state = controller.zones[zone_id]
            try:
                if "preset" in entry["action"]:
                    await controller.load_preset(zone_id, entry["action"]["preset"])
                else:
                    await controller.patch(zone_id, ZonePatch(power=False))
            except ShmError as error:
                state.error = f"TIME {entry['time']}: {error}"
                controller.broadcast()

    def now(self) -> datetime:
        """Return the current time in the schedule's zone, or the server's local time."""
        if self.tz:
            return datetime.now(ZoneInfo(self.tz))
        return datetime.now()  # noqa: DTZ005 - the schedule runs in the server's local time

    async def _run(self) -> None:
        while True:
            try:
                await self.run_due(self.now())
            except Exception:
                log.exception("Schedule run failed")
            await asyncio.sleep(INTERVAL_S)
