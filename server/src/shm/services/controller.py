import asyncio
import json
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from shm.core.config import Setup
from shm.core.env import EnvSettings
from shm.core.errors import InvalidInputError, NotFoundError, ServiceUnavailableError
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS, BRIDGE_STATE
from shm.devices.adapters import ZigbeeGroupAdapter, build_adapters
from shm.devices.zones import (
    ZonePatch,
    ZoneState,
    apply_patch,
    apply_report,
    initial_zones,
    normalize_active,
    normalize_disabled,
    set_disabled,
)
from shm.services.library import Library
from shm.services.mqtt_transport import (
    LampOffErrors,
    MqttCallbacks,
    MqttFactory,
    MqttTransport,
    paho_client,
)


class Controller:
    """Scene state, library, device reports and panel snapshots."""

    def __init__(
        self,
        setup: Setup,
        library: Library,
        env: EnvSettings,
        *,
        mqtt_factory: MqttFactory = paho_client,
    ) -> None:
        self.instance_id = uuid4().hex
        self._sequence = 0
        self.setup = setup
        self.zones = initial_zones(setup)
        self.library = library
        for zone_id, devices in self.library.disabled.items():
            set_disabled(self.zones[zone_id], devices)
        self.adapters = build_adapters(setup)

        # Transport state reports, by topic.
        self.report_topics = {
            adapter.state_topic: zone_id for zone_id, adapter in self.adapters.items()
        }
        self.demo = env.shm_demo
        self.mqtt_connected = False
        self.bridge_online = False
        self._group_members: dict[str, list[str | None]] | None = None
        self._device_names: dict[str, str] | None = None
        self._clients: set[asyncio.Queue[str]] = set()
        self.transport = MqttTransport(
            env,
            self.adapters,
            MqttCallbacks(
                state=self.zone,
                report=self.handle_report,
                connection=self._set_connected,
                bridge_online=lambda: self.bridge_online,
                send_done=self._send_done,
                send_succeeded=self._send_succeeded,
                off_errors=self._set_off_errors,
                off_accepted=self.library.clear_pending_off,
            ),
            mqtt_factory,
        )

    def snapshot(self) -> dict[str, Any]:
        """Return every scene's public state by id."""
        return {key: value.json() for key, value in self.zones.items()}

    def message(self) -> dict[str, Any]:
        """Return the state message of `GET /api/state` and the WebSocket."""
        return {
            "zones": self.snapshot(),
            "sync": {"instance_id": self.instance_id, "sequence": self._sequence},
            "library": self.library.public(),
            "mqtt_connected": self.mqtt_connected or self.demo,
        }

    async def start(self) -> None:
        """Connect to MQTT, or mark every scene online in demo mode."""
        if self.demo:
            for zone in self.zones.values():
                zone.online = True
            self.broadcast()
        else:
            self.transport.start(self.library.pending_off)

    async def stop(self) -> None:
        """Await MQTT shutdown."""
        await self.transport.stop()

    def _set_connected(self, connected: bool) -> None:
        self.mqtt_connected = connected
        if not connected:
            self.bridge_online = False
            self._reset_zigbee_session()
            for zone in self.zones.values():
                zone.online = False
        self.broadcast()

    def _reset_zigbee_session(self) -> None:
        self._group_members = None
        self._device_names = None
        self.transport.bridge_offline()
        for zone in self.zones.values():
            if zone.kind == "zigbee":
                zone.pending = False

    def _send_done(self, zone_id: str, error: str | None) -> None:
        state = self.zones[zone_id]
        if error is not None:
            state.errors.send = error
        if state.pending or error is not None:
            state.pending = False
            self.broadcast()

    def _send_succeeded(self, zone_id: str) -> None:
        state = self.zones[zone_id]
        if state.errors.send is not None:
            previous = state.error
            state.errors.send = None
            if previous != state.error:
                self.broadcast()

    def _set_off_errors(self, errors: LampOffErrors) -> None:
        by_zone: dict[str, list[str]] = {}
        for (zone_id, device), error in errors.items():
            by_zone.setdefault(zone_id, []).append(f"{device}: {error}")
        for zone_id, state in self.zones.items():
            messages = by_zone.get(zone_id)
            state.errors.conf_off = "CONF OFF " + "; ".join(messages) if messages else None
        self.broadcast()

    def handle_report(self, topic: str, report: object) -> None:
        """Apply a Zigbee2MQTT bridge message or a scene's state report."""
        if topic == BRIDGE_STATE:
            self._apply_bridge_state(report)
            return
        if topic == BRIDGE_GROUPS:
            self._group_members = self._read_group_members(report)
            self._update_group_status()
            self.broadcast()
            return
        if topic == BRIDGE_DEVICES:
            self._device_names = self._read_device_names(report)
            self._update_group_status()
            self.broadcast()
            return
        zone_id = self.report_topics.get(topic)
        if zone_id is None or not isinstance(report, dict):
            return
        self._apply_zone_report(zone_id, report)

    def _apply_bridge_state(self, report: object) -> None:
        online = isinstance(report, dict) and report.get("state") == "online"
        was_online = self.bridge_online
        if was_online and not online:
            self._reset_zigbee_session()
        self.bridge_online = online
        self._update_group_status()
        if online and not was_online:
            self.transport.retry_pending_off()
        self.broadcast()

    def _apply_zone_report(self, zone_id: str, report: dict[str, Any]) -> None:
        state = self.zones[zone_id]
        adapter = self.adapters[zone_id]
        group = adapter if isinstance(adapter, ZigbeeGroupAdapter) else None
        # The group may report OFF while lamp-by-lamp commands reach bulbs in different orders.
        changed = apply_report(
            state,
            report,
            values=not self.transport.held(zone_id),
            keep_power=group is not None and group.per_lamp(state),
        )
        if changed is None:
            return
        if changed:
            self.transport.invalidate_sent(zone_id)
        if group is not None and report.get("online") is not False and not report.get("error"):
            self._update_group_status()
        self.broadcast()

    def _update_group_status(self) -> None:
        for zone_id, adapter in self.adapters.items():
            if isinstance(adapter, ZigbeeGroupAdapter):
                self._update_zone_group_status(self.zones[zone_id], adapter.group)

    @staticmethod
    def _read_group_members(report: object) -> dict[str, list[str | None]] | None:
        if not isinstance(report, list):
            return None
        groups: dict[str, list[str | None]] = {}
        for group in report:
            if not isinstance(group, dict):
                continue
            name, members = group.get("friendly_name"), group.get("members")
            if isinstance(name, str) and isinstance(members, list):
                groups[name] = [
                    member["ieee_address"]
                    if isinstance(member, dict) and isinstance(member.get("ieee_address"), str)
                    else None
                    for member in members
                ]
        return groups

    @staticmethod
    def _read_device_names(report: object) -> dict[str, str] | None:
        if not isinstance(report, list):
            return None
        names: dict[str, str] = {}
        for device in report:
            if isinstance(device, dict):
                address, name = device.get("ieee_address"), device.get("friendly_name")
                if isinstance(address, str) and isinstance(name, str):
                    names[address] = name
        return names

    def _update_zone_group_status(self, zone: ZoneState, group: str) -> None:
        zone.online = False
        zone.errors.status = None
        zone.errors.group = None
        if not self.bridge_online or self._group_members is None or self._device_names is None:
            return
        members = self._group_members.get(group)
        if members is None:
            zone.errors.group = "Zigbee group is missing"
            return
        names = {
            self._device_names.get(address) if address is not None else None for address in members
        }
        if names.difference(zone.devices):
            zone.errors.group = "Zigbee group has unexpected members"
            return
        enabled = set(zone.devices).difference(zone.disabled)
        count = len(enabled.intersection(names))
        if count < len(enabled):
            zone.errors.group = f"Bulbs in group: {count}/{len(enabled)}"
            return
        zone.online = True

    def zone(self, zone_id: str) -> ZoneState:
        """Return a scene's state or raise NotFoundError."""
        if zone_id not in self.zones:
            raise NotFoundError("Unknown zone")
        return self.zones[zone_id]

    async def patch(self, zone_id: str, patch: ZonePatch) -> ZoneState:
        """Change a scene and send its command through the scene's rate-limited sender."""
        state = self.zone(zone_id)
        changes = patch.model_dump(exclude_unset=True)
        disabled = self._validate_lamp_changes(state, changes)
        self._check_ready(zone_id, patch)
        has_conf = "disabled" in patch.model_fields_set
        newly_disabled: list[str] = []
        if has_conf:
            newly_disabled = self.library.set_disabled(zone_id, disabled, queue_off=not self.demo)
            set_disabled(state, disabled)
        apply_patch(state, changes)
        adapter = self.adapters[zone_id]
        if not self.demo and has_conf and isinstance(adapter, ZigbeeGroupAdapter):
            self._update_zone_group_status(state, adapter.group)
            self.transport.disable_lamps(zone_id, newly_disabled)
        if self.demo or (isinstance(adapter, ZigbeeGroupAdapter) and not state.online):
            state.pending = False
        else:
            self.transport.changed(zone_id)
        self.broadcast()
        return state

    @staticmethod
    def _validate_lamp_changes(state: ZoneState, changes: dict[str, Any]) -> list[str]:
        disabled = state.disabled
        try:
            if "disabled" in changes:
                requested = changes.pop("disabled")
                if requested is None:
                    raise ValueError("disabled must be a list of devices")
                disabled = normalize_disabled(state, requested)
            if "active" in changes:
                if changes["active"] is None:
                    raise ValueError("active must be a list of lamps")
                changes["active"] = normalize_active(state, changes["active"], disabled=disabled)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        return disabled

    def _check_ready(self, zone_id: str, patch: ZonePatch) -> None:
        adapter = self.adapters[zone_id]
        if not self.demo and not self.mqtt_connected:
            raise ServiceUnavailableError("MQTT broker is unavailable")
        if not self.demo and isinstance(adapter, ZigbeeGroupAdapter):
            if patch.model_fields_set == {"disabled"}:
                if not self.bridge_online:
                    raise ServiceUnavailableError("Zigbee bridge is unavailable")
            elif not self.zones[zone_id].online:
                raise ServiceUnavailableError("Zigbee group is not ready")
        if not adapter.effects and (
            "effect" in patch.model_fields_set or patch.velocity is not None
        ):
            raise InvalidInputError("Effects are only available for strip scenes")

    # Presets and schedule

    async def save_preset(self, zone_id: str, slot: int, name: str | None) -> dict[str, Any]:
        """Store the scene's parameters in a preset slot."""
        state = self.zone(zone_id)
        try:
            preset = self.library.store(zone_id, slot, state.json(), name)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        self.broadcast()
        return preset

    async def clear_preset(self, zone_id: str, slot: int) -> None:
        """Delete a preset."""
        self.zone(zone_id)
        try:
            self.library.clear(zone_id, slot)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        except KeyError as error:
            raise NotFoundError("Empty slot") from error
        self.broadcast()

    async def load_preset(self, zone_id: str, slot: int) -> ZoneState:
        """Apply a preset; the slot stays marked until the next change."""
        state = self.zone(zone_id)
        try:
            preset = self.library.preset(zone_id, slot)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        if preset is None:
            raise NotFoundError("Empty slot")
        try:
            patch = ZonePatch.model_validate(preset["state"])
        except ValidationError as error:
            issue = error.errors(include_url=False, include_context=False, include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            detail = f"{field}: {issue['msg']}" if field else issue["msg"]
            raise InvalidInputError(f"Invalid preset {slot}: {detail}") from error
        if patch.active is not None:
            patch.active = [
                device
                for device in patch.active
                if device in state.devices and device not in state.disabled
            ]
        await self.patch(zone_id, patch)
        state.preset = slot
        self.broadcast()
        return state

    async def add_entry(
        self,
        zone_id: str,
        entry: object,
        key: str | None = None,
    ) -> dict[str, Any]:
        """Add a schedule entry."""
        self.zone(zone_id)
        try:
            result, created = self.library.add_entry(zone_id, entry, key)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        if created:
            self.broadcast()
        return result

    async def update_entry(self, zone_id: str, entry_id: str, entry: object) -> dict[str, Any]:
        """Replace a schedule entry."""
        self.zone(zone_id)
        try:
            updated = self.library.update_entry(zone_id, entry_id, entry)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        except KeyError as error:
            raise NotFoundError("Unknown entry") from error
        self.broadcast()
        return updated

    async def remove_entry(self, zone_id: str, entry_id: str) -> None:
        """Delete a schedule entry."""
        self.zone(zone_id)
        try:
            self.library.remove_entry(zone_id, entry_id)
        except KeyError as error:
            raise NotFoundError("Unknown entry") from error
        self.broadcast()

    # Panels

    def _state_frame(self) -> str:
        return json.dumps(
            {"type": "state", **self.message()},
            ensure_ascii=False,
            separators=(",", ":"),
        )

    def subscribe(self) -> asyncio.Queue[str]:
        """Register a panel and queue the current state."""
        mailbox: asyncio.Queue[str] = asyncio.Queue(maxsize=1)
        mailbox.put_nowait(self._state_frame())
        self._clients.add(mailbox)
        return mailbox

    def unsubscribe(self, mailbox: asyncio.Queue[str]) -> None:
        """Remove a panel's queue."""
        self._clients.discard(mailbox)

    def broadcast(self) -> None:
        """Queue the latest state for each panel without waiting for the network."""
        self._sequence += 1
        if not self._clients:
            return
        frame = self._state_frame()
        for mailbox in self._clients:
            if mailbox.full():
                mailbox.get_nowait()
                mailbox.task_done()
            mailbox.put_nowait(frame)
