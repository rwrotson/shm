from typing import Any

from shm.services.controller import Controller
from shm.services.library import Library


class ScheduleService:
    """Add, replace and delete the TIME schedule entries of each scene."""

    def __init__(self, controller: Controller, library: Library) -> None:
        self.controller = controller
        self.library = library

    async def add(self, zone_id: str, entry: object, key: str | None = None) -> dict[str, Any]:
        """Add a schedule entry, or return the existing entry for a matching create retry."""
        self.controller.zone(zone_id)
        result, created = self.library.add_entry(zone_id, entry, key)
        if created:
            self.controller.panels.broadcast()
        return result

    async def update(self, zone_id: str, entry_id: str, entry: object) -> dict[str, Any]:
        """Replace a schedule entry."""
        self.controller.zone(zone_id)
        updated = self.library.update_entry(zone_id, entry_id, entry)
        self.controller.panels.broadcast()
        return updated

    async def remove(self, zone_id: str, entry_id: str) -> None:
        """Delete a schedule entry."""
        self.controller.zone(zone_id)
        self.library.remove_entry(zone_id, entry_id)
        self.controller.panels.broadcast()
