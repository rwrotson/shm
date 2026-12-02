import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from shm.core.errors import ServiceUnavailableError, ShmError
from shm.core.logs import get_logger
from shm.devices.zones import ZonePatch
from shm.services.controller import Controller
from shm.services.library import due_entries

log = get_logger(__name__)

INTERVAL_S = 15


class Scheduler:
    """Run the TIME schedule entries of every scene in the server's time zone."""

    def __init__(self, controller: Controller, tz: ZoneInfo | None = None) -> None:
        self.controller = controller
        self._tz = tz

        # Completed and skipped entries share a key across a repeated wall-clock minute.
        self._finished: set[tuple[datetime, str]] = set()
        self._waiting: dict[tuple[datetime, str], tuple[str, str, int]] = {}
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
        minute = now.replace(tzinfo=None, second=0, microsecond=0, fold=0)
        self._expire_retries(minute, now.fold)
        for zone_id, entry in due_entries(controller.library.schedule, now):
            key = (minute, entry["id"])
            if key in self._finished:
                continue
            self._waiting.pop(key, None)
            try:
                if "preset" in entry["action"]:
                    await controller.load_preset(zone_id, entry["action"]["preset"])
                else:
                    await controller.patch(zone_id, ZonePatch(power=False))
            except ServiceUnavailableError as error:
                self._waiting[key] = (zone_id, str(error), now.fold)
            except ShmError as error:
                state = controller.zones[zone_id]
                state.errors.status = f"TIME {now:%H:%M}: {error}"
                controller.broadcast()
            finally:
                if key not in self._waiting:
                    self._finished.add(key)

    def _expire_retries(self, minute: datetime, fold: int) -> None:
        for key, (zone_id, reason, scheduled_fold) in tuple(self._waiting.items()):
            scheduled_minute, entry_id = key
            if (scheduled_minute, scheduled_fold) != (minute, fold):
                del self._waiting[key]
                self._finished.add(key)
                log.warning(
                    "Skipped schedule entry %s for scene %s at %s: %s",
                    entry_id,
                    zone_id,
                    scheduled_minute.isoformat(sep=" ", timespec="minutes"),
                    reason,
                )

    def now(self) -> datetime:
        """Return the current time in the schedule's zone, or the server's local time."""
        if self._tz is not None:
            return datetime.now(self._tz)
        return datetime.now()  # noqa: DTZ005 - the schedule runs in the server's local time

    async def _run(self) -> None:
        while True:
            try:
                await self.run_due(self.now())
            except Exception:
                log.exception("Schedule run failed")
            await asyncio.sleep(INTERVAL_S)
