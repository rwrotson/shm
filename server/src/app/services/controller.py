import asyncio
import json
import math
import time
from typing import Any
from uuid import uuid4

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from app.core.config import Setup
from app.core.env import EnvSettings
from app.core.errors import InvalidInputError, NotFoundError, ServiceUnavailableError
from app.core.logs import get_logger
from app.devices.adapters import Sent, ZigbeeGroupAdapter, build_adapters
from app.devices.strip import EFFECTS
from app.devices.zones import (
    ZonePatch,
    ZoneState,
    apply_patch,
    apply_report,
    initial_zones,
    normalize_active,
    normalize_disabled,
    set_disabled,
)
from app.services.library import Library
from app.services.pacing import RESERVE, BroadcastWindow, plan_send

log = get_logger(__name__)

BRIDGE_STATE = "zigbee2mqtt/bridge/state"
BRIDGE_GROUPS = "zigbee2mqtt/bridge/groups"
OFF_RETRY_S = 1
OFF_ERROR_PREFIX = "CONF OFF "


class Controller:
    """Scene states, their MQTT transport and the panels that watch them."""

    def __init__(self, setup: Setup, library: Library, env: EnvSettings) -> None:
        self.instance_id = uuid4().hex
        self._sequence = 0
        self.setup = setup
        self.env = env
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
        self.group_members: dict[str | None, int] = {}
        self._mqtt: mqtt.Client | None = None
        self._pending_off: dict[tuple[str, str], str] = {}
        self._off_retry: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[asyncio.Queue[str]] = set()
        # One rate-limited sender per scene (`_send`), the scenes changed since their last
        # command, what was last sent to each topic, and until when the scene's reports are stale.
        self._senders: dict[str, asyncio.Task[None]] = {}
        self._wake: dict[str, asyncio.Event] = {zone_id: asyncio.Event() for zone_id in self.zones}
        self._sent: dict[str, Sent] = {zone_id: {} for zone_id in self.zones}
        self._held_until: dict[str, float] = {}
        # When each scene last sent and last changed, and the coordinator's broadcast table that
        # every Zigbee group shares.
        self._last_sent: dict[str, float] = {}
        self._changed_at: dict[str, float] = {}
        self.window = BroadcastWindow(
            ZigbeeGroupAdapter.broadcast_limit,
            ZigbeeGroupAdapter.broadcast_lifetime,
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
        self._loop = asyncio.get_running_loop()
        if self.demo:
            for zone in self.zones.values():
                zone.online = True
            return
        client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id="shm-api")
        if self.env.mqtt_username:
            client.username_pw_set(self.env.mqtt_username, self.env.mqtt_password)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.connect_async(self.env.mqtt_host, self.env.mqtt_port)
        client.loop_start()
        self._mqtt = client

    async def stop(self) -> None:
        """Cancel pending commands and disconnect from MQTT."""
        for task in tuple(self._senders.values()):
            task.cancel()
        if self._off_retry:
            self._off_retry.cancel()
            await asyncio.gather(self._off_retry, return_exceptions=True)
        if self._mqtt:
            self._mqtt.disconnect()
            self._mqtt.loop_stop()

    # MQTT callbacks run on paho's thread and hand over to the event loop.

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason.is_failure:
            log.warning("MQTT connection refused: %s", reason)
            return
        for topic in self.report_topics:
            client.subscribe(topic)
        client.subscribe(BRIDGE_STATE)
        client.subscribe(BRIDGE_GROUPS)
        if self._loop is None:
            raise RuntimeError("MQTT connected before the controller started")
        self._loop.call_soon_threadsafe(self._set_connected, True)  # noqa: FBT003 - callback args

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.DisconnectFlags,
        _reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if self._loop:
            self._loop.call_soon_threadsafe(self._set_connected, False)  # noqa: FBT003

    def _set_connected(self, connected: bool) -> None:
        self.mqtt_connected = connected
        # The devices may have changed meanwhile: the next command of every scene is complete.
        for sent in self._sent.values():
            sent.clear()
        if not connected:
            self.bridge_online = False
            for zone in self.zones.values():
                zone.online = False
        if connected:
            self._publish_pending_off()
        self.broadcast()

    def _on_message(
        self,
        _client: mqtt.Client,
        _userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
        try:
            report = json.loads(message.payload)
        except UnicodeDecodeError, json.JSONDecodeError:
            log.warning("Invalid MQTT payload on %s", message.topic)
            return
        if self._loop:
            self._loop.call_soon_threadsafe(self.handle_report, message.topic, report)

    def handle_report(self, topic: str, report: object) -> None:
        """Apply a Zigbee2MQTT bridge message or a scene's state report."""
        if topic == BRIDGE_STATE:
            self.bridge_online = isinstance(report, dict) and report.get("state") == "online"
            self._update_group_status()
            self.broadcast()
            return
        if topic == BRIDGE_GROUPS:
            if isinstance(report, list):
                self.group_members = {
                    group.get("friendly_name"): len(group.get("members", []))
                    for group in report
                    if isinstance(group, dict)
                }
                self._update_group_status()
                self.broadcast()
            return
        zone_id = self.report_topics.get(topic)
        if zone_id is None or not isinstance(report, dict):
            return
        self._apply_zone_report(zone_id, report)
        self.broadcast()

    def _apply_zone_report(self, zone_id: str, report: dict[str, Any]) -> None:
        state = self.zones[zone_id]
        if report.get("online") is False:
            state.online = False
            state.pending = False
        elif report.get("error"):
            state.error = str(report["error"])
            state.pending = False
        else:
            adapter = self.adapters[zone_id]
            group = isinstance(adapter, ZigbeeGroupAdapter)
            # Lamp-by-lamp commands reach the bulbs in any order, so the group's state passes
            # through OFF (all members off) while the mask changes; it is not the scene's power.
            keep_power = isinstance(adapter, ZigbeeGroupAdapter) and adapter.per_lamp(state)
            power = state.power
            apply_report(state, report, values=not self._held(zone_id))
            if keep_power:
                state.power = power
            if group:
                self._update_group_status()

    def _held(self, zone_id: str) -> bool:
        """Whether the scene's commands are on their way, so its reports may be stale."""
        return zone_id in self._senders or time.monotonic() < self._held_until.get(zone_id, 0)

    def _update_group_status(self) -> None:
        for zone_id, adapter in self.adapters.items():
            if not isinstance(adapter, ZigbeeGroupAdapter):
                continue
            zone = self.zones[zone_id]
            count = self.group_members.get(adapter.group, 0)

            # Disabled lamps may have left the group.
            expected = len(zone.devices) - len(zone.disabled)
            zone.online = self.bridge_online and count >= expected
            missing = self.bridge_online and count < expected
            zone.error = f"Bulbs in group: {count}/{expected}" if missing else None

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
        newly_disabled = [device for device in disabled if device not in state.disabled]
        if "disabled" in patch.model_fields_set:
            self.library.set_disabled(zone_id, disabled)
            set_disabled(state, disabled)
        apply_patch(state, changes)
        if not self.demo and "disabled" in patch.model_fields_set:
            self._disable_lamps(zone_id, newly_disabled)
        if self.demo:
            state.pending = False
        else:
            self._changed_at[zone_id] = time.monotonic()
            self._wake[zone_id].set()
            self._start_sender(zone_id)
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
        if (
            not self.demo
            and isinstance(adapter, ZigbeeGroupAdapter)
            and not self.zones[zone_id].online
        ):
            raise ServiceUnavailableError("Zigbee group is not ready")
        if not adapter.effects and (
            "effect" in patch.model_fields_set or patch.velocity is not None
        ):
            raise InvalidInputError("Effects are only available for strip scenes")
        if patch.effect is not None and patch.effect not in EFFECTS:
            raise InvalidInputError("Unknown effect")

    def _disable_lamps(self, zone_id: str, newly_disabled: list[str]) -> None:
        """Queue an addressed OFF only after the disabling change has been saved."""
        disabled = self.zones[zone_id].disabled
        for key in tuple(self._pending_off):
            if key[0] == zone_id and key[1] not in disabled:
                del self._pending_off[key]
        if newly_disabled:
            self._sent[zone_id].pop(self.adapters[zone_id].topic, None)
        for device in newly_disabled:
            key = (zone_id, device)
            self._pending_off[key] = "MQTT broker is unavailable"
            self._publish_off(key)
        if self._pending_off and self._off_retry is None:
            self._off_retry = asyncio.create_task(self._retry_off())

    def _publish_off(self, key: tuple[str, str]) -> None:
        zone_id, device = key
        if not self._mqtt or not self.mqtt_connected:
            return
        topic = f"zigbee2mqtt/{device}/set"
        adapter = self.adapters[zone_id]
        payload = {"state": "OFF"}
        result = self._mqtt.publish(
            topic,
            json.dumps(payload),
            qos=adapter.qos,
            retain=adapter.retain,
        )
        if result.rc == mqtt.MQTT_ERR_SUCCESS:
            del self._pending_off[key]
            self._sent[zone_id][topic] = payload
        else:
            self._pending_off[key] = mqtt.error_string(result.rc)

    def _publish_pending_off(self) -> None:
        for key in tuple(self._pending_off):
            self._publish_off(key)

    async def _retry_off(self) -> None:
        try:
            while self._pending_off:
                await asyncio.sleep(OFF_RETRY_S)
                if self.mqtt_connected and self._pending_off:
                    before = self._pending_off.copy()
                    self._publish_pending_off()
                    if self._pending_off != before:
                        self.broadcast()
        finally:
            self._off_retry = None

    def _show_off_errors(self) -> None:
        for (zone_id, device), error in self._pending_off.items():
            state = self.zones[zone_id]
            message = f"{device}: {error}"
            if state.error and state.error.startswith(OFF_ERROR_PREFIX):
                state.error += f"; {message}"
            else:
                state.error = f"{OFF_ERROR_PREFIX}{message}"

    def _start_sender(self, zone_id: str) -> None:
        if zone_id not in self._senders:
            self._senders[zone_id] = asyncio.create_task(self._run_sender(zone_id))

    async def _run_sender(self, zone_id: str) -> None:
        try:
            await self._send(zone_id)
        finally:
            del self._senders[zone_id]

    async def _send(self, zone_id: str) -> None:
        """Send the scene's changes, paced by `plan_send`; the latest state always goes out last.

        Changes made while a command waits only wake the sender. Each paced change fades over the
        gap since the previous one, so the lamps move smoothly between sparse commands. Once the
        scene is idle for the adapter's settle delay, the adapter's settle commands of the burst
        go out (Zigbee: the final brightness through Zigbee2MQTT, see `level_command`).
        """
        adapter = self.adapters[zone_id]
        state = self.zones[zone_id]
        wake = self._wake[zone_id]
        burst: list[tuple[str, dict[str, Any]]] = []
        sent_any = False
        while True:
            if wake.is_set():
                commands = await self._change(zone_id)
                burst += commands
            else:
                commands = adapter.settle(self._settle_burst(state, adapter.topic, burst))
                if not commands:
                    break
                cost = adapter.broadcasts(commands)
                if not await self._idle(zone_id, adapter.settle_delay, cost):
                    continue
                burst = []
            if not commands:
                continue
            if not self._publish(zone_id, commands):
                self.broadcast()
                return
            sent_any = True
            now = time.monotonic()
            self.window.add(adapter.broadcasts(commands), now)
            self._last_sent[zone_id] = now
            self._held_until[zone_id] = now + adapter.hold
        # Unconfirmed commands, or nothing to send: no report will end the pending state.
        if state.pending and not (sent_any and adapter.reports):
            state.pending = False
            self.broadcast()

    @staticmethod
    def _settle_burst(
        state: ZoneState,
        group_topic: str,
        burst: list[tuple[str, dict[str, Any]]],
    ) -> list[tuple[str, dict[str, Any]]]:
        if not state.disabled:
            return burst
        excluded = {group_topic, *(f"zigbee2mqtt/{device}/set" for device in state.disabled)}
        return [(topic, payload) for topic, payload in burst if topic not in excluded]

    async def _change(self, zone_id: str) -> list[tuple[str, dict[str, Any]]]:
        """Wait until the scene's latest change may go out, then return its commands."""
        adapter = self.adapters[zone_id]
        state = self.zones[zone_id]
        while True:
            now = time.monotonic()
            last = self._last_sent.get(zone_id, -math.inf)
            preview = adapter.commands(state, dict(self._sent[zone_id]))
            plan = plan_send(
                self.window,
                now,
                cost=adapter.broadcasts(preview),
                last_sent=last,
                interval=adapter.interval,
                quiet_at=self._changed_at.get(zone_id, now) + adapter.quiet,
            )
            if plan.delay <= 0:
                break
            await asyncio.sleep(plan.delay)
        self._wake[zone_id].clear()
        gap = now - last
        cap = adapter.interval if plan.final else adapter.max_transition
        transition = 0.0 if gap > adapter.max_transition else min(gap, cap)
        return adapter.commands(state, self._sent[zone_id], transition)

    async def _idle(self, zone_id: str, delay: float, cost: int) -> bool:
        """Wait `delay` seconds, then for room for `cost` broadcasts beside the reserve.

        Return False as soon as the scene changes: its new change goes first.
        """
        wake = self._wake[zone_id]
        try:
            await asyncio.wait_for(wake.wait(), delay)
        except TimeoutError:
            pass
        else:
            return False
        while self.window.free(now := time.monotonic()) - RESERVE < cost:
            expiry = self.window.next_expiry(now)
            try:
                await asyncio.wait_for(wake.wait(), (expiry or now) - now)
            except TimeoutError:
                continue
            return False
        return True

    def _publish(self, zone_id: str, commands: list[tuple[str, dict[str, Any]]]) -> bool:
        adapter = self.adapters[zone_id]
        state = self.zones[zone_id]
        if self._mqtt is None:
            raise RuntimeError("MQTT client is not started")
        for topic, payload in commands:
            result = self._mqtt.publish(
                topic,
                json.dumps(payload),
                qos=adapter.qos,
                retain=adapter.retain,
            )
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                state.error = mqtt.error_string(result.rc)
                state.pending = False
                # What reached the devices is unknown: the next command is complete.
                self._sent[zone_id].clear()
                return False
        return True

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
        values = dict(preset["state"])
        if "active" in values:
            values["active"] = [
                device
                for device in values["active"]
                if device in state.devices and device not in state.disabled
            ]
        await self.patch(zone_id, ZonePatch.model_validate(values))
        state.preset = slot
        self.broadcast()
        return state

    async def add_entry(self, zone_id: str, entry: object) -> dict[str, Any]:
        """Add a schedule entry."""
        self.zone(zone_id)
        try:
            created = self.library.add_entry(zone_id, entry)
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        self.broadcast()
        return created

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
        for state in self.zones.values():
            if state.error and state.error.startswith(OFF_ERROR_PREFIX):
                state.error = None
        self._show_off_errors()
        if not self._clients:
            return
        frame = self._state_frame()
        for mailbox in self._clients:
            if mailbox.full():
                mailbox.get_nowait()
                mailbox.task_done()
            mailbox.put_nowait(frame)
