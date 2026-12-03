import asyncio
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from shm.core.env import EnvSettings
from shm.core.errors import LibraryWriteError
from shm.core.logs import get_logger
from shm.core.mqtt_topics import BRIDGE_TOPICS, zigbee_command_topic
from shm.devices.adapters import LightAdapter, Sent, ZigbeeGroupAdapter
from shm.devices.raw_levels import RawLevels
from shm.devices.zones import ZoneState
from shm.services.pacing import RESERVE, BroadcastWindow, plan_send

log = get_logger(__name__)

OFF_RETRY_S = 1
WAITING_FOR_BRIDGE = "Waiting for MQTT broker and Zigbee bridge"

type LampOffKey = tuple[str, str]
type LampOffErrors = dict[LampOffKey, str]
type MqttFactory = Callable[[], mqtt.Client]


def paho_client() -> mqtt.Client:
    """Create the broker client with the callback API used by this transport."""
    return mqtt.Client(CallbackAPIVersion.VERSION2, client_id="shm-api")


@dataclass(frozen=True)
class MqttCallbacks:
    """Scene state and notifications exchanged on the asyncio event loop."""

    state: Callable[[str], ZoneState]
    report: Callable[[str, object], None]
    connection: Callable[[bool], None]
    bridge_online: Callable[[], bool]
    send_done: Callable[[str, str | None], None]
    send_succeeded: Callable[[str], None]
    off_errors: Callable[[LampOffErrors], None]
    off_accepted: Callable[[str, str], None]


@dataclass(frozen=True)
class _PendingOff:
    error: str
    accepted: bool = False


@dataclass
class SceneSend:
    """Outcome of the main command batch for an accepted scene revision."""

    revision: int
    done: bool = False
    error: str | None = None


class MqttTransport:
    """Hand off broker events and send scene commands in device order and at device pace."""

    def __init__(
        self,
        env: EnvSettings,
        adapters: dict[str, LightAdapter],
        callbacks: MqttCallbacks,
        client_factory: MqttFactory,
    ) -> None:
        self.env = env
        self.adapters = adapters
        self.callbacks = callbacks
        self._client_factory = client_factory
        self._mqtt: mqtt.Client | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected = False
        self._pending_off: dict[LampOffKey, _PendingOff] = {}
        self._off_retry: asyncio.Task[None] | None = None
        self._senders: dict[str, asyncio.Task[None]] = {}
        self._scene_sends: dict[str, SceneSend] = {}
        self._wake = {zone_id: asyncio.Event() for zone_id in adapters}
        self._sent: dict[str, Sent] = {zone_id: {} for zone_id in adapters}
        self._pending_levels: dict[str, RawLevels] = {}
        self._held_until: dict[str, float] = {}
        self._last_sent: dict[str, float] = {}
        self._changed_at: dict[str, float] = {}
        self.window = BroadcastWindow(
            ZigbeeGroupAdapter.broadcast_limit,
            ZigbeeGroupAdapter.broadcast_lifetime,
        )

    def start(self, pending_off: dict[str, list[str]]) -> None:
        """Restore waiting OFFs, register callbacks and start Paho's network thread."""
        self._loop = asyncio.get_running_loop()
        self._pending_off = {
            (zone_id, device): _PendingOff(WAITING_FOR_BRIDGE)
            for zone_id, devices in pending_off.items()
            for device in devices
        }
        self._start_off_retry()
        self._report_off_changes({})
        client = self._client_factory()
        self._mqtt = client
        if self.env.mqtt_username:
            client.username_pw_set(self.env.mqtt_username, self.env.mqtt_password)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.connect_async(self.env.mqtt_host, self.env.mqtt_port)
        client.loop_start()

    async def stop(self) -> None:
        """Stop accepting events, finish cancelling senders, then join Paho's thread."""
        self._loop = None
        self._connected = False
        for zone_id in self._senders:
            self._finish_scene_send(zone_id, "MQTT transport stopped")
        tasks = list(self._senders.values())
        if self._off_retry:
            tasks.append(self._off_retry)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._senders.clear()
        self._off_retry = None
        self._pending_off.clear()
        client, self._mqtt = self._mqtt, None
        if client:
            await asyncio.to_thread(self._disconnect, client)

    @staticmethod
    def _disconnect(client: mqtt.Client) -> None:
        try:
            client.disconnect()
        finally:
            client.loop_stop()

    def _dispatch(self, client: mqtt.Client, action: Callable[[], None]) -> None:
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._deliver, client, action)

    def _deliver(self, client: mqtt.Client, action: Callable[[], None]) -> None:
        if self._loop is not None and client is self._mqtt:
            action()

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
        self._dispatch(client, partial(self._subscribe, client))

    def _subscribe(self, client: mqtt.Client) -> None:
        for adapter in self.adapters.values():
            client.subscribe(adapter.state_topic)
        for topic in BRIDGE_TOPICS:
            client.subscribe(topic)
        self._set_connected(connected=True)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.DisconnectFlags,
        _reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        self._dispatch(client, partial(self._set_connected, connected=False))

    def _set_connected(self, *, connected: bool) -> None:
        self._connected = connected
        # The devices may have changed meanwhile: the next command of every scene is complete.
        for sent in self._sent.values():
            sent.clear()
        self.callbacks.connection(connected)
        if connected:
            self.retry_pending_off()

    def _on_message(
        self,
        client: mqtt.Client,
        _userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
        try:
            report = json.loads(message.payload)
        except UnicodeDecodeError, json.JSONDecodeError:
            log.warning("Invalid MQTT payload on %s", message.topic)
            return
        self._dispatch(client, partial(self.callbacks.report, message.topic, report))

    def held(self, zone_id: str) -> bool:
        """Whether the scene's commands are on their way, so its reports may be stale."""
        return zone_id in self._senders or time.monotonic() < self._held_until.get(zone_id, 0)

    def invalidate_sent(self, zone_id: str) -> None:
        """Forget what was sent so the scene's next command is complete."""
        self._sent[zone_id].clear()

    def bridge_offline(self) -> None:
        """Forget Zigbee sends and discard queued scene commands from the previous session."""
        for zone_id, adapter in self.adapters.items():
            if isinstance(adapter, ZigbeeGroupAdapter):
                self.invalidate_sent(zone_id)
                self._wake[zone_id].clear()
                self._pending_levels.pop(zone_id, None)
                sender = self._senders.pop(zone_id, None)
                if sender is not None:
                    self._finish_scene_send(
                        zone_id,
                        "Zigbee bridge is unavailable"
                        if self._connected
                        else "MQTT broker is unavailable",
                    )
                    sender.cancel()

    def scene_send(self, zone_id: str) -> SceneSend | None:
        """Return the latest queued revision's main send status."""
        return self._scene_sends.get(zone_id)

    def _finish_scene_send(self, zone_id: str, error: str | None) -> None:
        outcome = self._scene_sends[zone_id]
        if not outcome.done:
            outcome.error = error
            outcome.done = True

    def changed(self, zone_id: str) -> None:
        """Send the scene's latest state, or wake its existing sender."""
        adapter = self.adapters[zone_id]
        state = self.callbacks.state(zone_id)
        self._scene_sends[zone_id] = SceneSend(state.revision)
        pending = self._pending_levels.get(zone_id)
        if pending and isinstance(adapter, ZigbeeGroupAdapter):
            adapter.retarget(state, pending)
        self._changed_at[zone_id] = time.monotonic()
        self._wake[zone_id].set()
        if zone_id not in self._senders:
            self._senders[zone_id] = asyncio.create_task(self._run_sender(zone_id))

    def disable_lamps(self, zone_id: str, newly_disabled: list[str]) -> None:
        """Queue an addressed OFF only after the disabling change has been saved."""
        before = self._pending_off.copy()
        disabled = self.callbacks.state(zone_id).disabled
        for key in tuple(self._pending_off):
            if key[0] == zone_id and key[1] not in disabled:
                del self._pending_off[key]
        if newly_disabled:
            self._sent[zone_id].pop(self.adapters[zone_id].topic, None)
        for device in newly_disabled:
            key = (zone_id, device)
            self._pending_off[key] = _PendingOff(WAITING_FOR_BRIDGE)
            self._publish_off(key)
        self._start_off_retry()
        self._report_off_changes(before)

    def _start_off_retry(self) -> None:
        if self._pending_off and self._off_retry is None:
            self._off_retry = asyncio.create_task(self._retry_off())

    def _publish_off(self, key: LampOffKey) -> None:
        zone_id, device = key
        if not self._pending_off[key].accepted:
            if not self._connected or not self.callbacks.bridge_online():
                return
            topic = zigbee_command_topic(device)
            payload = {"state": "OFF"}
            error = self._publish_one(zone_id, topic, payload)
            if error is not None:
                self._pending_off[key] = _PendingOff(error)
                return
            self._sent[zone_id][topic] = payload
        try:
            self.callbacks.off_accepted(zone_id, device)
        except LibraryWriteError as error:
            self._pending_off[key] = _PendingOff(str(error), accepted=True)
        else:
            del self._pending_off[key]

    def retry_pending_off(self) -> None:
        """Retry addressed OFFs after connectivity changes or a retry interval."""
        before = self._pending_off.copy()
        for key in tuple(self._pending_off):
            self._publish_off(key)
        self._report_off_changes(before)

    def _report_off_changes(self, before: dict[LampOffKey, _PendingOff]) -> None:
        if self._pending_off != before:
            self.callbacks.off_errors(
                {key: attempt.error for key, attempt in self._pending_off.items()},
            )

    async def _retry_off(self) -> None:
        try:
            while self._pending_off:
                await asyncio.sleep(OFF_RETRY_S)
                self.retry_pending_off()
        finally:
            self._off_retry = None

    async def _run_sender(self, zone_id: str) -> None:
        try:
            await self._send(zone_id)
        finally:
            if self._senders.get(zone_id) is asyncio.current_task():
                self._finish_scene_send(zone_id, "Scene sender stopped")
                self._pending_levels.pop(zone_id, None)
                del self._senders[zone_id]

    async def _send(self, zone_id: str) -> None:
        """Send the scene's changes, paced by `plan_send`; the latest state always goes out last.

        Changes made while a command waits only wake the sender. Each paced change fades over the
        gap since the previous one, so the lamps move smoothly between sparse commands. After
        the settle delay, Zigbee's current brightness goes through Zigbee2MQTT for topics whose
        last brightness command was raw (see `level_command`).
        """
        adapter = self.adapters[zone_id]
        wake = self._wake[zone_id]
        pending = self._pending_levels.setdefault(zone_id, RawLevels())
        sent_any = False
        commands: list[tuple[str, dict[str, Any]]] | None
        while True:
            changed = wake.is_set()
            if changed:
                commands = await self._change(zone_id)
            else:
                commands = await self._settle(zone_id, pending)
            if commands is None:
                break
            error = self._publish(zone_id, commands)
            if changed:
                self._finish_scene_send(zone_id, error)
            if not commands:
                continue
            if error is not None:
                self.callbacks.send_done(zone_id, error)
                return
            sent_any = True
            self._record_send(zone_id, commands, main=changed)
        # Unconfirmed commands, or nothing to send: no report will end the pending state.
        if not (sent_any and adapter.reports):
            self.callbacks.send_done(zone_id, None)

    def _record_send(
        self,
        zone_id: str,
        commands: list[tuple[str, dict[str, Any]]],
        *,
        main: bool,
    ) -> None:
        adapter = self.adapters[zone_id]
        if main and isinstance(adapter, ZigbeeGroupAdapter):
            self._pending_levels[zone_id].track(commands)
        now = time.monotonic()
        self._last_sent[zone_id] = now
        self._held_until[zone_id] = now + adapter.hold
        self.callbacks.send_succeeded(zone_id)

    async def _settle(
        self,
        zone_id: str,
        pending: RawLevels,
    ) -> list[tuple[str, dict[str, Any]]] | None:
        """Return the corrections, an empty list if woken, or None if the sender is done."""
        adapter = self.adapters[zone_id]
        state = self.callbacks.state(zone_id)
        if not pending or not isinstance(adapter, ZigbeeGroupAdapter) or not state.online:
            return None
        commands = adapter.settle(state, pending)
        if not commands:
            return None
        if not await self._idle(zone_id, adapter.settle_delay, adapter.broadcasts(commands)):
            return []
        commands = adapter.settle(state, pending) if state.online else []
        pending.clear()
        return commands

    async def _change(self, zone_id: str) -> list[tuple[str, dict[str, Any]]] | None:
        """Wait until the scene's latest change may go out, then return its commands."""
        adapter = self.adapters[zone_id]
        wake = self._wake[zone_id]
        while True:
            wake.clear()
            state = self.callbacks.state(zone_id)
            unavailable = self._scene_unavailable(state)
            if unavailable is not None:
                self._finish_scene_send(zone_id, unavailable)
                self.callbacks.send_done(zone_id, None)
                return None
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
            try:
                async with asyncio.timeout(plan.delay):
                    await wake.wait()
            except TimeoutError:
                pass
        gap = now - last
        cap = adapter.interval if plan.final else adapter.max_transition
        transition = 0.0 if gap > adapter.max_transition else min(gap, cap)
        return adapter.commands(state, self._sent[zone_id], transition)

    async def _idle(self, zone_id: str, delay: float, cost: int) -> bool:
        """Wait `delay` seconds, then wait for broadcast capacity beyond the reserve if needed.

        Return False as soon as the scene changes: its new change goes first.
        """
        wake = self._wake[zone_id]
        try:
            await asyncio.wait_for(wake.wait(), delay)
        except TimeoutError:
            pass
        else:
            return False
        while cost > 0 and self.window.free(now := time.monotonic()) - RESERVE < cost:
            expiry = self.window.next_expiry(now)
            try:
                await asyncio.wait_for(wake.wait(), (expiry or now) - now)
            except TimeoutError:
                continue
            return False
        return not wake.is_set()

    def _scene_unavailable(self, state: ZoneState) -> str | None:
        if not self._connected:
            return "MQTT broker is unavailable"
        if state.kind == "zigbee" and not state.online:
            return "Zigbee group is not ready"
        return None

    def _publish(self, zone_id: str, commands: list[tuple[str, dict[str, Any]]]) -> str | None:
        adapter = self.adapters[zone_id]
        for topic, payload in commands:
            error = self._publish_one(zone_id, topic, payload)
            if error is not None:
                # What reached the devices is unknown: the next command is complete.
                self._sent[zone_id].clear()
                return error
            cost = adapter.broadcasts([(topic, payload)])
            if cost:
                self.window.add(cost, time.monotonic())
        return None

    def _publish_one(self, zone_id: str, topic: str, payload: dict[str, Any]) -> str | None:
        client = self._mqtt
        if client is None:
            return "MQTT broker is unavailable"
        adapter = self.adapters[zone_id]
        try:
            result = client.publish(
                topic,
                json.dumps(payload),
                qos=adapter.qos,
                retain=adapter.retain,
            )
        except (OSError, ValueError) as error:
            return str(error)
        return None if result.rc == mqtt.MQTT_ERR_SUCCESS else mqtt.error_string(result.rc)
