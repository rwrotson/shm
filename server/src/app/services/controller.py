from __future__ import annotations

import asyncio
import json
import logging
import math
import os
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any

import paho.mqtt.client as mqtt
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shm.config import Setup, load_setup
from shm.domain import (
    ZigbeeGroupAdapter, ZoneState, apply_patch, apply_report, build_adapters, initial_zones, normalize_active,
    normalize_disabled, set_disabled,
)
from shm.library import Library, due_entries
from shm.strip import EFFECTS

log = logging.getLogger(__name__)


class ZonePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    power: bool | None = None
    hue: float | None = Field(default=None, ge=0, le=360, allow_inf_nan=False)
    saturation: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    brightness: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    effect: str | None = None
    velocity: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    active: list[str] | None = None
    disabled: list[str] | None = None

    @field_validator("hue", "saturation", "brightness", "velocity", mode="before")
    @classmethod
    def finite_number(cls, value: Any) -> float | None:
        if value is None:
            return None
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("value must be a finite number")
        return float(value)

    @model_validator(mode="after")
    def nonempty(self) -> "ZonePatch":
        if not self.model_fields_set:
            raise ValueError("at least one property is required")
        return self


class PresetSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None


class Controller:
    def __init__(self, setup: Setup, demo: bool = False, library: Library | None = None) -> None:
        self.setup = setup
        self.zones = initial_zones(setup)
        self.library = library or Library.open(setup)
        for zone_id, devices in self.library.disabled.items():
            set_disabled(self.zones[zone_id], devices)
        # Schedule entries already run, by id and minute.
        self._fired: set[str] = set()
        self._scheduler: asyncio.Task[None] | None = None
        self.adapters = build_adapters(setup)
        # Transport state reports, by topic.
        self.report_topics = {adapter.state_topic: zone_id for zone_id, adapter in self.adapters.items()}
        self.demo = demo
        self.mqtt_connected = False
        self.bridge_online = False
        self.group_members: dict[str, int] = {}
        self._mqtt: mqtt.Client | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[WebSocket] = set()
        self._flush_tasks: dict[str, asyncio.Task[None]] = {}

    def snapshot(self) -> dict[str, Any]:
        return {key: value.json() for key, value in self.zones.items()}

    def message(self) -> dict[str, Any]:
        return {"zones": self.snapshot(), "library": self.library.public(), "mqtt_connected": self.mqtt_connected or self.demo}

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._scheduler = asyncio.create_task(self._run_schedule())
        if self.demo:
            for zone in self.zones.values():
                zone.online = True
            return
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="shm-api")
        username = os.getenv("MQTT_USERNAME")
        if username:
            client.username_pw_set(username, os.getenv("MQTT_PASSWORD"))
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.connect_async(os.getenv("MQTT_HOST", "localhost"), int(os.getenv("MQTT_PORT", "1883")))
        client.loop_start()
        self._mqtt = client

    async def stop(self) -> None:
        if self._scheduler:
            self._scheduler.cancel()
        for task in self._flush_tasks.values():
            task.cancel()
        if self._mqtt:
            self._mqtt.disconnect()
            self._mqtt.loop_stop()

    def _on_connect(self, client: mqtt.Client, _userdata: Any, _flags: Any, reason: Any, _properties: Any) -> None:
        if reason.is_failure:
            log.warning("MQTT connection refused: %s", reason)
            return
        for topic in self.report_topics:
            client.subscribe(topic)
        client.subscribe("zigbee2mqtt/bridge/state")
        client.subscribe("zigbee2mqtt/bridge/groups")
        assert self._loop is not None
        self._loop.call_soon_threadsafe(self._set_connected, True)

    def _on_disconnect(self, _client: mqtt.Client, _userdata: Any, _flags: Any, _reason: Any, _properties: Any) -> None:
        if self._loop:
            self._loop.call_soon_threadsafe(self._set_connected, False)

    def _set_connected(self, connected: bool) -> None:
        self.mqtt_connected = connected
        if not connected:
            self.bridge_online = False
            for zone in self.zones.values():
                zone.online = False
        asyncio.create_task(self.broadcast())

    def _on_message(self, _client: mqtt.Client, _userdata: Any, message: mqtt.MQTTMessage) -> None:
        try:
            report = json.loads(message.payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            log.warning("Invalid MQTT payload on %s", message.topic)
            return
        if self._loop:
            self._loop.call_soon_threadsafe(self._handle_report, message.topic, report)

    def _handle_report(self, topic: str, report: Any) -> None:
        if topic == "zigbee2mqtt/bridge/state":
            self.bridge_online = isinstance(report, dict) and report.get("state") == "online"
            self._update_group_status()
            asyncio.create_task(self.broadcast())
            return
        if topic == "zigbee2mqtt/bridge/groups":
            if isinstance(report, list):
                self.group_members = {
                    group.get("friendly_name"): len(group.get("members", []))
                    for group in report if isinstance(group, dict)
                }
                self._update_group_status()
                asyncio.create_task(self.broadcast())
            return
        zone_id = self.report_topics.get(topic)
        if zone_id is None or not isinstance(report, dict):
            return
        state = self.zones[zone_id]
        if report.get("online") is False:
            state.online = False
            state.pending = False
        elif report.get("error"):
            state.error = str(report["error"])
            state.pending = False
        else:
            apply_report(state, report)
            if isinstance(self.adapters[zone_id], ZigbeeGroupAdapter):
                self._update_group_status()
        asyncio.create_task(self.broadcast())

    def _update_group_status(self) -> None:
        for zone_id, adapter in self.adapters.items():
            if not isinstance(adapter, ZigbeeGroupAdapter):
                continue
            zone = self.zones[zone_id]
            count = self.group_members.get(adapter.group, 0)
            # Disabled lamps may have left the group.
            expected = len(zone.devices) - len(zone.disabled)
            zone.online = self.bridge_online and count >= expected
            zone.error = f"Bulbs in group: {count}/{expected}" if self.bridge_online and count < expected else None

    async def patch(self, zone_id: str, patch: ZonePatch) -> ZoneState:
        if zone_id not in self.zones:
            raise HTTPException(404, "Unknown zone")
        if not self.demo and not self.mqtt_connected:
            raise HTTPException(503, "MQTT broker is unavailable")
        adapter = self.adapters[zone_id]
        if not self.demo and isinstance(adapter, ZigbeeGroupAdapter) and not self.zones[zone_id].online:
            raise HTTPException(503, "Zigbee group is not ready")
        if not adapter.effects and ("effect" in patch.model_fields_set or patch.velocity is not None):
            raise HTTPException(422, "Effects are only available for strip scenes")
        if patch.effect is not None and patch.effect not in EFFECTS:
            raise HTTPException(422, "Unknown effect")
        state = self.zones[zone_id]
        changes = patch.model_dump(exclude_unset=True)
        if "active" in changes:
            if changes["active"] is None:
                raise HTTPException(422, "active must be a list of lamps")
            try:
                changes["active"] = normalize_active(state, changes["active"])
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
        newly_disabled: list[str] = []
        if "disabled" in changes:
            disabled = changes.pop("disabled")
            if disabled is None:
                raise HTTPException(422, "disabled must be a list of devices")
            try:
                disabled = normalize_disabled(state, disabled)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            newly_disabled = [device for device in disabled if device not in state.disabled]
            set_disabled(state, disabled)
            self.library.set_disabled(zone_id, disabled)
        apply_patch(state, changes)
        # A lamp is switched off once as it is disabled; afterwards it gets no commands.
        if newly_disabled and self._mqtt and not self.demo:
            for device in newly_disabled:
                self._mqtt.publish(f"zigbee2mqtt/{device}/set", json.dumps({"state": "OFF"}))
        if self.demo:
            state.pending = False
        else:
            old_task = self._flush_tasks.get(zone_id)
            if old_task:
                old_task.cancel()
            self._flush_tasks[zone_id] = asyncio.create_task(self._flush(zone_id))
        await self.broadcast()
        return state

    async def _flush(self, zone_id: str) -> None:
        adapter = self.adapters[zone_id]
        await asyncio.sleep(adapter.flush_delay)
        state = self.zones[zone_id]
        assert self._mqtt is not None
        for topic, payload in adapter.messages(state):
            result = self._mqtt.publish(
                topic, json.dumps(payload),
                qos=adapter.qos,
                retain=adapter.retain,
            )
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                state.error = mqtt.error_string(result.rc)
                state.pending = False
                await self.broadcast()
                return

    # Presets and schedule

    def _zone(self, zone_id: str) -> ZoneState:
        if zone_id not in self.zones:
            raise HTTPException(404, "Unknown zone")
        return self.zones[zone_id]

    async def save_preset(self, zone_id: str, slot: int, name: str | None) -> dict[str, Any]:
        state = self._zone(zone_id)
        try:
            preset = self.library.store(zone_id, slot, state.json(), name)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        await self.broadcast()
        return preset

    async def clear_preset(self, zone_id: str, slot: int) -> None:
        self._zone(zone_id)
        try:
            self.library.clear(zone_id, slot)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except KeyError as error:
            raise HTTPException(404, "Empty slot") from error
        await self.broadcast()

    async def load_preset(self, zone_id: str, slot: int) -> ZoneState:
        state = self._zone(zone_id)
        try:
            preset = self.library.preset(zone_id, slot)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if preset is None:
            raise HTTPException(404, "Empty slot")
        values = dict(preset["state"])
        if "active" in values:
            values["active"] = [device for device in values["active"] if device in state.devices and device not in state.disabled]
        await self.patch(zone_id, ZonePatch(**values))
        state.preset = slot
        await self.broadcast()
        return state

    async def add_entry(self, zone_id: str, entry: Any) -> dict[str, Any]:
        self._zone(zone_id)
        try:
            created = self.library.add_entry(zone_id, entry)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        await self.broadcast()
        return created

    async def update_entry(self, zone_id: str, entry_id: str, entry: Any) -> dict[str, Any]:
        self._zone(zone_id)
        try:
            updated = self.library.update_entry(zone_id, entry_id, entry)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except KeyError as error:
            raise HTTPException(404, "Unknown entry") from error
        await self.broadcast()
        return updated

    async def remove_entry(self, zone_id: str, entry_id: str) -> None:
        self._zone(zone_id)
        try:
            self.library.remove_entry(zone_id, entry_id)
        except KeyError as error:
            raise HTTPException(404, "Unknown entry") from error
        await self.broadcast()

    async def run_due(self, now: datetime) -> None:
        """Run the schedule entries due at `now` (server local time)."""
        for zone_id, entry in due_entries(self.library.schedule, now, self._fired):
            state = self.zones[zone_id]
            try:
                if "preset" in entry["action"]:
                    await self.load_preset(zone_id, entry["action"]["preset"])
                else:
                    await self.patch(zone_id, ZonePatch(power=False))
            except HTTPException as error:
                state.error = f"TIME {entry['time']}: {error.detail}"
                await self.broadcast()

    async def _run_schedule(self) -> None:
        while True:
            try:
                # TZ names the schedule's time zone (tzdata ships with the API extra for slim images).
                zone = os.getenv("TZ")
                await self.run_due(datetime.now(ZoneInfo(zone)) if zone else datetime.now())
            except Exception:
                log.exception("Schedule run failed")
            await asyncio.sleep(15)

    async def broadcast(self) -> None:
        snapshot = {"type": "state", **self.message()}
        for client in tuple(self._clients):
            try:
                await client.send_json(snapshot)
            except Exception:
                self._clients.discard(client)

    async def websocket(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._clients.add(websocket)
        await websocket.send_json({"type": "state", **self.message()})
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            self._clients.discard(websocket)


controller = Controller(load_setup(), demo=os.getenv("SHM_DEMO") == "1")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await controller.start()
    yield
    await controller.stop()


app = FastAPI(title="SHM Lights", lifespan=lifespan)


@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    return controller.setup.public()


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    return controller.message()


@app.patch("/api/zones/{zone_id}")
async def patch_zone(zone_id: str, patch: ZonePatch) -> dict[str, Any]:
    return (await controller.patch(zone_id, patch)).json()


@app.put("/api/zones/{zone_id}/presets/{slot}")
async def save_preset(zone_id: str, slot: int, body: PresetSave) -> dict[str, Any]:
    return await controller.save_preset(zone_id, slot, body.name)


@app.delete("/api/zones/{zone_id}/presets/{slot}", status_code=204)
async def clear_preset(zone_id: str, slot: int) -> None:
    await controller.clear_preset(zone_id, slot)


@app.post("/api/zones/{zone_id}/presets/{slot}/load")
async def load_preset(zone_id: str, slot: int) -> dict[str, Any]:
    return (await controller.load_preset(zone_id, slot)).json()


@app.post("/api/zones/{zone_id}/schedule")
async def add_entry(zone_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    return await controller.add_entry(zone_id, entry)


@app.put("/api/zones/{zone_id}/schedule/{entry_id}")
async def update_entry(zone_id: str, entry_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    return await controller.update_entry(zone_id, entry_id, entry)


@app.delete("/api/zones/{zone_id}/schedule/{entry_id}", status_code=204)
async def remove_entry(zone_id: str, entry_id: str) -> None:
    await controller.remove_entry(zone_id, entry_id)


@app.websocket("/api/ws")
async def websocket_state(websocket: WebSocket) -> None:
    await controller.websocket(websocket)
