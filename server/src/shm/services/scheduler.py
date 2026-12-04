import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from shm.core.errors import ServiceUnavailableError, ShmError
from shm.core.logs import get_logger
from shm.devices.zones import ZonePatch
from shm.services.controller import Controller
from shm.services.library import Library, due_entries
from shm.services.library_models import PresetAction, ScheduleEntry
from shm.services.presets import PresetService

log = get_logger(__name__)

INTERVAL_S = 15


@dataclass(frozen=True)
class _Attempt:
    zone_id: str
    entry: ScheduleEntry
    revision: int
    fold: int
    error: str | None = None


class Scheduler:
    """Run the TIME schedule entries of every scene in the server's time zone."""

    def __init__(
        self,
        presets: PresetService,
        controller: Controller,
        library: Library,
        tz: ZoneInfo | None = None,
        *,
        executed: Iterable[tuple[datetime, str]] = (),
    ) -> None:
        """`executed` holds the execution keys a replaced scheduler already ran."""
        self.presets = presets
        self.controller = controller
        self.library = library
        self._tz = tz

        # Completed and skipped entries share a key across a repeated wall-clock minute.
        self._finished: set[tuple[datetime, str]] = set(executed)
        self._waiting: dict[tuple[datetime, str], _Attempt] = {}
        self._task: asyncio.Task[None] | None = None

    def executed(self) -> set[tuple[datetime, str]]:
        """Return the keys that must not run again: finished ones and sends still in flight.

        Attempts waiting to retry after an unavailable service are left out, so a replacing
        scheduler may run them in the same minute.
        """
        sent = {key for key, attempt in self._waiting.items() if attempt.error is None}
        return self._finished | sent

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
        try:
            self._check_attempts(minute, now.fold)
            for zone_id, entry in due_entries(self.library.schedule, now):
                key = (minute, entry.id)
                if key in self._finished or key in self._waiting:
                    continue
                self._finished.add(key)
                try:
                    action = entry.fields.action
                    if isinstance(action, PresetAction):
                        await self.presets.load(zone_id, action.preset)
                    else:
                        await controller.patch(zone_id, ZonePatch(power=False))
                except ServiceUnavailableError as error:
                    self._waiting[key] = _Attempt(
                        zone_id,
                        entry,
                        controller.revision(zone_id),
                        now.fold,
                        str(error),
                    )
                    self._finished.remove(key)
                except ShmError as error:
                    controller.set_time_error(zone_id, f"TIME {now:%H:%M}: {error}")
                else:
                    if not controller.demo:
                        self._waiting[key] = _Attempt(
                            zone_id,
                            entry,
                            controller.revision(zone_id),
                            now.fold,
                        )
                        self._finished.remove(key)
        finally:
            local_day = minute.toordinal()
            self._finished = {
                key for key in self._finished if local_day - 1 <= key[0].toordinal() <= local_day
            }

    def _check_attempts(self, minute: datetime, fold: int) -> None:
        controller = self.controller
        for key, attempt in tuple(self._waiting.items()):
            zone_id = attempt.zone_id
            entries = self.library.schedule.get(zone_id, [])
            if controller.revision(zone_id) != attempt.revision or not any(
                entry is attempt.entry for entry in entries
            ):
                del self._waiting[key]
                self._finished.add(key)
                continue
            reason = attempt.error
            if reason is None:
                outcome = controller.transport.scene_send(zone_id)
                if outcome is None or outcome.revision != attempt.revision or not outcome.done:
                    continue
                reason = outcome.error
            del self._waiting[key]
            scheduled_minute, entry_id = key
            if reason is not None and (scheduled_minute, attempt.fold) == (minute, fold):
                continue  # Let the due-entry loop retry this execution.
            self._finished.add(key)
            if reason is not None:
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
