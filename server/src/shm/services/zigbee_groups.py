"""Declarative Zigbee2MQTT group sync: make the bridge's groups match the setup's Zigbee scenes."""

import asyncio
import time
from collections.abc import Callable, Mapping
from typing import Any

from shm.core.config import Setup
from shm.core.logs import get_logger
from shm.core.mqtt_topics import group_request_topic
from shm.devices.zones import ZoneState
from shm.services.zigbee_bridge import ZigbeeBridge

log = get_logger(__name__)

# One request: its group, the device (None for group add/remove) and the operation.
type Request = tuple[str, str | None, str]
type Publish = Callable[[str, dict[str, Any]], str | None]

ADD = "add"
REMOVE = "remove"
MEMBER_ADD = "members/add"
MEMBER_REMOVE = "members/remove"


class ZigbeeGroups:
    """Send the group, member add and member remove requests the setup needs, each once.

    Only groups of the setup's Zigbee scenes and their part groups (and groups queued by `drop`)
    are touched. A request is not repeated until the group's member list changes in
    `bridge/groups` or `timeout` passes.
    """

    timeout = 10.0

    def __init__(
        self,
        bridge: ZigbeeBridge,
        zones: Mapping[str, ZoneState],
        setup: Setup,
        publish: Publish,
        ready: Callable[[], bool],
    ) -> None:
        self._bridge = bridge
        self._zones = zones
        # Every group the setup wants (scene groups and part groups): its scene and its lamps.
        self._groups: dict[str, tuple[str, tuple[str, ...]]] = {}
        for scene in setup.scenes:
            if scene.kind == "zigbee":
                self._groups[scene.topic] = (scene.id, scene.devices)
                for part_group, lamps in scene.part_groups:
                    self._groups[part_group] = (scene.id, lamps)
        self._publish = publish
        self._ready = ready
        self.sent: dict[Request, float] = {}
        self._seen: dict[str, list[str | None]] = {}
        self.dropped: set[str] = set()
        self._timer: asyncio.TimerHandle | None = None

    def drop(self, groups: set[str]) -> None:
        """Queue groups of deleted scenes for removal once the bridge is reachable."""
        self.dropped |= groups - self._groups.keys()

    def reset(self) -> None:
        """Forget what was sent and every sync error: a new bridge session starts."""
        self.sent.clear()
        self._seen.clear()
        self.cancel()
        for zone in self._zones.values():
            zone.errors.sync = None

    def cancel(self) -> None:
        """Stop the resend timer."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def groups_changed(self) -> None:
        """Allow new requests for every group whose members differ from the last list."""
        current = self._bridge.group_members or {}
        for key in [key for key in self.sent if current.get(key[0]) != self._seen.get(key[0])]:
            del self.sent[key]
        self._seen = {name: list(members) for name, members in current.items()}

    def handle_response(self, topic: str, report: object) -> bool:
        """Show a failed request on its scene, or clear it on success; return whether it changed."""
        if not isinstance(report, dict):
            return False
        data = report.get("data")
        data = data if isinstance(data, dict) else {}
        group = next(
            (
                data[key]
                for key in ("group", "friendly_name", "id")
                if isinstance(data.get(key), str)
            ),
            None,
        )
        owner = self._groups.get(group) if group is not None else None
        zone = self._zones.get(owner[0]) if owner is not None else None
        if report.get("status") == "error":
            message = report.get("error")
            message = message if isinstance(message, str) and message else "Group request failed"
            log.warning("Zigbee2MQTT %s failed for group %s: %s", topic, group, message)
            if zone is None or zone.errors.sync == message:
                return False
            zone.errors.sync = message
            return True
        if zone is not None and zone.errors.sync is not None:
            zone.errors.sync = None
            return True
        return False

    def reconcile(self) -> None:
        """Send the requests the bridge's groups still need."""
        bridge = self._bridge
        if not self._ready() or bridge.group_members is None or bridge.device_names is None:
            return
        current = bridge.group_members
        paired = set(bridge.device_names.values())
        wanted: list[Request] = []
        for group, (zone_id, lamps_of_group) in self._groups.items():
            zone = self._zones[zone_id]
            members = current.get(group)
            if members is None:
                if lamps_of_group:
                    wanted.append((group, None, ADD))
                continue
            present = {self._name(address): address for address in members}
            for name, address in present.items():
                if name not in lamps_of_group:
                    wanted.append((group, name or address, MEMBER_REMOVE))
            wanted.extend(
                (group, lamp, MEMBER_ADD)
                for lamp in lamps_of_group
                if lamp not in zone.disabled and lamp in paired and lamp not in present
            )
            if not any(request[0] == group for request in wanted):
                zone.errors.sync = None
        wanted.extend((group, None, REMOVE) for group in sorted(self.dropped) if group in current)
        self.dropped.intersection_update(current)
        self._send(wanted)

    def _name(self, address: str | None) -> str | None:
        names = self._bridge.device_names or {}
        return names.get(address) if address is not None else None

    def _send(self, wanted: list[Request]) -> None:
        now = time.monotonic()
        for request in wanted:
            sent = self.sent.get(request)
            if sent is not None and now - sent < self.timeout:
                continue
            group, device, operation = request
            if operation == ADD:
                payload: dict[str, Any] = {"friendly_name": group}
            elif operation == REMOVE:
                payload = {"id": group}
            else:
                payload = {"group": group, "device": device}
            error = self._publish(group_request_topic(operation), payload)
            if error is not None:
                log.warning("Zigbee group request %s for %s not sent: %s", operation, group, error)
            self.sent[request] = now
        self.sent = {key: at for key, at in self.sent.items() if now - at < self.timeout}
        self._arm()

    def _arm(self) -> None:
        self.cancel()
        if not self.sent:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        oldest = min(self.sent.values())
        delay = max(oldest + self.timeout - time.monotonic(), 0) + 0.01
        self._timer = loop.call_later(delay, self.reconcile)
