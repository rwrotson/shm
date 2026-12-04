"""One scene's sender: its commands in device order and at device pace."""

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Protocol

from shm.devices.adapters import LightAdapter, Sent, ZigbeeGroupAdapter
from shm.devices.raw_levels import RawLevels
from shm.devices.zones import ZoneState
from shm.services.mqtt.callbacks import MqttCallbacks
from shm.services.mqtt.connection import MqttConnection
from shm.services.pacing import RESERVE, BroadcastWindow, plan_send

type Commands = list[tuple[str, dict[str, Any]]]


class WindowHolder(Protocol):
    """Holds the broadcast window shared by every scene; it may be replaced at any time."""

    window: BroadcastWindow


@dataclass
class SceneSend:
    """Outcome of the main command batch for an accepted scene revision."""

    revision: int
    done: bool = False
    error: str | None = None


class SceneSender:
    """A scene's sent cache, pacing state and sender task."""

    def __init__(
        self,
        zone_id: str,
        adapter: LightAdapter,
        callbacks: MqttCallbacks,
        connection: MqttConnection,
        holder: WindowHolder,
    ) -> None:
        self.zone_id = zone_id
        self.adapter = adapter
        self.callbacks = callbacks
        self.connection = connection
        # Read the window through the holder at each use: tests replace it after construction.
        self._holder = holder
        self.wake = asyncio.Event()
        self.sent: Sent = {}
        self.levels = RawLevels()
        self.held_until = 0.0
        self.last_sent = -math.inf
        self.changed_at: float | None = None
        self.task: asyncio.Task[None] | None = None
        self.outcome: SceneSend | None = None

    @property
    def running(self) -> bool:
        """Whether the sender task runs."""
        return self.task is not None

    def held(self) -> bool:
        """Whether the scene's commands are on their way, so its reports may be stale."""
        return self.running or time.monotonic() < self.held_until

    def invalidate(self) -> None:
        """Forget what was sent so the scene's next command is complete."""
        self.sent.clear()

    def changed(self) -> None:
        """Send the scene's latest state, or wake the running sender."""
        state = self.callbacks.state(self.zone_id)
        self.outcome = SceneSend(state.revision)
        if self.levels and isinstance(self.adapter, ZigbeeGroupAdapter):
            self.adapter.retarget(state, self.levels)
        self.changed_at = time.monotonic()
        self.wake.set()
        if self.task is None:
            self.task = asyncio.create_task(self._run())

    def cancel(self, error: str) -> None:
        """Discard the queued commands and corrections; fail a running send with `error`."""
        self.invalidate()
        self.wake.clear()
        self.levels.clear()
        task, self.task = self.task, None
        if task is not None:
            self.finish(error)
            task.cancel()

    def finish(self, error: str | None) -> None:
        """Record the outcome of the latest revision's main send, once."""
        outcome = self.outcome
        if outcome is not None and not outcome.done:
            outcome.error = error
            outcome.done = True

    async def _run(self) -> None:
        try:
            await self._send()
        finally:
            if self.task is asyncio.current_task():
                self.finish("Scene sender stopped")
                self.levels.clear()
                self.task = None

    async def _send(self) -> None:
        """Send the scene's changes, paced by `plan_send`; the latest state always goes out last.

        Changes made while a command waits only wake the sender. Each paced change fades over the
        gap since the previous one, so the lamps move smoothly between sparse commands. After
        the settle delay, Zigbee's current brightness goes through Zigbee2MQTT for topics whose
        last brightness command was raw (see `level_command`).
        """
        sent_any = False
        commands: Commands | None
        while True:
            changed = self.wake.is_set()
            if changed:
                commands = await self._change()
            else:
                commands = await self._settle()
            if commands is None:
                break
            # No await from the final budget check in `_change` to the window accounting.
            error = self._publish(commands)
            if changed:
                self.finish(error)
            if not commands:
                continue
            if error is not None:
                self.callbacks.send_done(self.zone_id, error)
                return
            sent_any = True
            self._record_send(commands, main=changed)
        # Unconfirmed commands, or nothing to send: no report will end the pending state.
        if not (sent_any and self.adapter.reports):
            self.callbacks.send_done(self.zone_id, None)

    def _record_send(self, commands: Commands, *, main: bool) -> None:
        if main and isinstance(self.adapter, ZigbeeGroupAdapter):
            self.levels.track(commands)
        now = time.monotonic()
        self.last_sent = now
        self.held_until = now + self.adapter.hold
        self.callbacks.send_succeeded(self.zone_id)

    async def _settle(self) -> Commands | None:
        """Return the corrections, an empty list if woken, or None if the sender is done."""
        adapter = self.adapter
        pending = self.levels
        state = self.callbacks.state(self.zone_id)
        if not pending or not isinstance(adapter, ZigbeeGroupAdapter) or not state.online:
            return None
        commands = adapter.settle(state, pending)
        if not commands:
            return None
        if not await self._idle(adapter.settle_delay, adapter.broadcasts(commands)):
            return []
        commands = adapter.settle(state, pending) if state.online else []
        pending.clear()
        return commands

    async def _change(self) -> Commands | None:
        """Wait until the scene's latest change may go out, then return its commands."""
        adapter = self.adapter
        wake = self.wake
        while True:
            wake.clear()
            state = self.callbacks.state(self.zone_id)
            unavailable = self._unavailable(state)
            if unavailable is not None:
                self.finish(unavailable)
                self.callbacks.send_done(self.zone_id, None)
                return None
            now = time.monotonic()
            last = self.last_sent
            preview = adapter.commands(state, dict(self.sent))
            plan = plan_send(
                self._holder.window,
                now,
                cost=adapter.broadcasts(preview),
                last_sent=last,
                interval=adapter.interval,
                quiet_at=(now if self.changed_at is None else self.changed_at) + adapter.quiet,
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
        return adapter.commands(state, self.sent, transition)

    async def _idle(self, delay: float, cost: int) -> bool:
        """Wait `delay` seconds, then wait for broadcast capacity beyond the reserve if needed.

        Return False as soon as the scene changes: its new change goes first.
        """
        wake = self.wake
        try:
            await asyncio.wait_for(wake.wait(), delay)
        except TimeoutError:
            pass
        else:
            return False
        # A cost beyond the spare window waits for an empty window, never for ever.
        cost = min(cost, self._holder.window.limit - RESERVE)
        while cost > 0 and self._holder.window.free(now := time.monotonic()) - RESERVE < cost:
            expiry = self._holder.window.next_expiry(now)
            try:
                await asyncio.wait_for(wake.wait(), (expiry or now) - now)
            except TimeoutError:
                continue
            return False
        return not wake.is_set()

    def _unavailable(self, state: ZoneState) -> str | None:
        if not self.connection.connected:
            return "MQTT broker is unavailable"
        if state.kind == "zigbee" and not state.online:
            return "Zigbee group is not ready"
        return None

    def _publish(self, commands: Commands) -> str | None:
        adapter = self.adapter
        for topic, payload in commands:
            error = self.connection.publish(
                topic,
                payload,
                qos=adapter.qos,
                retain=adapter.retain,
            )
            if error is not None:
                # What reached the devices is unknown: the next command is complete.
                self.sent.clear()
                return error
            cost = adapter.broadcasts([(topic, payload)])
            if cost:
                self._holder.window.add(cost, time.monotonic())
        return None
