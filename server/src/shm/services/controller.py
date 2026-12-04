from collections.abc import Mapping
from typing import Any

from shm.core.config import Setup
from shm.core.env import EnvSettings
from shm.core.errors import InvalidInputError, NotFoundError, ServiceUnavailableError
from shm.core.logs import get_logger
from shm.core.mqtt_topics import BRIDGE_GROUPS, BRIDGE_STATE, is_group_response
from shm.devices.adapters import ZigbeeGroupAdapter, build_adapters
from shm.devices.zones import (
    ZonePatch,
    ZoneState,
    apply_patch,
    apply_report,
    carry_over,
    initial_zones,
    normalize_active,
    normalize_disabled,
    normalize_lamps,
    normalize_parts,
    set_disabled,
)
from shm.services.library import Library
from shm.services.mqtt import (
    LampOffErrors,
    MqttCallbacks,
    MqttFactory,
    MqttTransport,
    paho_client,
)
from shm.services.pacing import BroadcastWindow
from shm.services.panels import PanelHub
from shm.services.zigbee_bridge import ZigbeeBridge
from shm.services.zigbee_groups import ZigbeeGroups

log = get_logger(__name__)


class Controller:
    """Scene state, device reports and scene changes; owns the panel hub and the Zigbee bridge."""

    def __init__(  # noqa: PLR0913 - the replaced runtime carries state and window
        self,
        setup: Setup,
        library: Library,
        env: EnvSettings,
        *,
        mqtt_factory: MqttFactory = paho_client,
        previous: Mapping[str, ZoneState] | None = None,
        window: BroadcastWindow | None = None,
    ) -> None:
        """`previous` holds the scenes of a replaced runtime whose state carries over.

        `window` is the replaced runtime's broadcast window.
        """
        self.setup = setup
        self.zones = initial_zones(setup)
        for zone_id, state in self.zones.items():
            if previous is not None and zone_id in previous:
                carry_over(state, previous[zone_id])
        self.library = library
        for zone_id, devices in self.library.disabled.items():
            set_disabled(self.zones[zone_id], devices)
        self.adapters = build_adapters(setup)

        # Transport state reports by topic: the scene and the part index of a part group's topic.
        self.report_topics: dict[str, tuple[str, int | None]] = {}
        for zone_id, adapter in self.adapters.items():
            self.report_topics[adapter.state_topic] = (zone_id, None)
            for index, topic in enumerate(adapter.part_state_topics):
                self.report_topics[topic] = (zone_id, index)
        self.demo = env.shm_demo
        self.mqtt_connected = False
        self.panels = PanelHub(self._panel_body)
        self.bridge = ZigbeeBridge()
        self.transport = MqttTransport(
            env,
            self.adapters,
            MqttCallbacks(
                state=self.zone,
                report=self.handle_report,
                connection=self._set_connected,
                bridge_online=lambda: self.bridge.online,
                send_done=self._send_done,
                send_succeeded=self._send_succeeded,
                off_errors=self._set_off_errors,
                off_accepted=self.library.clear_pending_off,
            ),
            mqtt_factory,
            window,
        )
        self.groups = ZigbeeGroups(
            self.bridge,
            self.zones,
            setup,
            self.transport.request,
            lambda: not self.demo and self.mqtt_connected and self.bridge.online,
            changed=self.panels.broadcast,
            dropped=self.library.dropped_groups,
            store=self.library.set_dropped_groups,
        )

    def snapshot(self) -> dict[str, Any]:
        """Return every scene's public state by id."""
        return {key: value.json() for key, value in self.zones.items()}

    def _panel_body(self) -> dict[str, Any]:
        return {
            "zones": self.snapshot(),
            "library": self.library.public(),
            "mqtt_connected": self.mqtt_connected or self.demo,
        }

    async def start(self) -> None:
        """Connect to MQTT, or mark every scene online in demo mode."""
        if self.demo:
            for zone in self.zones.values():
                zone.online = True
            self.panels.broadcast()
        else:
            self.transport.start(self.library.pending_off)

    async def stop(self) -> None:
        """Await MQTT shutdown, then close the panels' sockets so they reconnect."""
        self.groups.cancel()
        try:
            await self.transport.stop()
        finally:
            self.panels.close()

    def drop_groups(self, groups: set[str]) -> None:
        """Remove Zigbee2MQTT groups (scene and part groups) the setup dropped, once reachable."""
        self.groups.drop(groups)
        if self.groups.reconcile():
            self.panels.broadcast()

    def devices(self) -> list[dict[str, Any]]:
        """Return the Zigbee lights the bridge knows, with the scene each belongs to.

        Demo mode lists the configured lamps without addresses or models.
        """
        scenes = {
            device: scene.id
            for scene in self.setup.scenes
            if scene.kind == "zigbee"
            for device in scene.devices
        }
        if self.demo:
            return [
                {"name": name, "ieee": None, "model": None, "scene": scene_id}
                for name, scene_id in sorted(scenes.items())
            ]
        lights = self.bridge.light_devices() if self.bridge.online else None
        if lights is None:
            raise ServiceUnavailableError("Zigbee bridge is unavailable")
        return [
            {
                "name": device.name,
                "ieee": device.ieee,
                "model": device.model,
                "scene": scenes.get(device.name),
            }
            for device in sorted(lights, key=lambda device: device.name)
        ]

    def _set_connected(self, connected: bool) -> None:
        self.mqtt_connected = connected
        if not connected:
            self.bridge.online = False
            self._reset_zigbee_session()
            for zone in self.zones.values():
                zone.online = False
        self.panels.broadcast()

    def _reset_zigbee_session(self) -> None:
        self.bridge.reset()
        self.groups.reset()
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
            self.panels.broadcast()

    def _send_succeeded(self, zone_id: str) -> None:
        state = self.zones[zone_id]
        if state.errors.send is not None:
            previous = state.error
            state.errors.send = None
            if previous != state.error:
                self.panels.broadcast()

    def _set_off_errors(self, errors: LampOffErrors) -> None:
        by_zone: dict[str, list[str]] = {}
        for (zone_id, device), error in errors.items():
            by_zone.setdefault(zone_id, []).append(f"{device}: {error}")
        for zone_id, state in self.zones.items():
            messages = by_zone.get(zone_id)
            state.errors.conf_off = "CONF OFF " + "; ".join(messages) if messages else None
        self.panels.broadcast()

    def handle_report(self, topic: str, report: object) -> None:
        """Apply a Zigbee2MQTT bridge message or a scene's state report."""
        if topic == BRIDGE_STATE:
            self._apply_bridge_state(report)
            return
        if is_group_response(topic):
            if self.groups.handle_response(topic, report):
                self.panels.broadcast()
            return
        if self.bridge.handle(topic, report):
            self.bridge.update_all(self.zones, self.adapters, self.setup)
            if topic == BRIDGE_GROUPS:
                self.groups.groups_changed()
            self.groups.reconcile()
            self.panels.broadcast()
            return
        target = self.report_topics.get(topic)
        if target is None or not isinstance(report, dict):
            return
        self._apply_zone_report(*target, report)

    def _apply_bridge_state(self, report: object) -> None:
        online = isinstance(report, dict) and report.get("state") == "online"
        was_online = self.bridge.online
        if was_online and not online:
            self._reset_zigbee_session()
        if online != was_online:
            log.info("Zigbee2MQTT bridge %s", "online" if online else "offline")
        self.bridge.online = online
        self.bridge.update_all(self.zones, self.adapters, self.setup)
        if online and not was_online:
            self.transport.retry_pending_off()
            self.groups.reconcile()
        self.panels.broadcast()

    def _apply_zone_report(self, zone_id: str, part: int | None, report: dict[str, Any]) -> None:
        state = self.zones[zone_id]
        adapter = self.adapters[zone_id]
        group = adapter if isinstance(adapter, ZigbeeGroupAdapter) else None
        # The group may report OFF while lamp-by-lamp commands reach bulbs in different orders, and
        # its values describe no single lamp while lamps have their own parameters. A part group
        # reports only its part's values (`part`); the scene group keeps the scene's power.
        changed = apply_report(
            state,
            report,
            values=not self.transport.held(zone_id)
            and not (group is not None and group.overridden(state, part)),
            keep_power=group is not None and group.per_lamp(state),
            part=part,
        )
        if changed is None:
            return
        if changed:
            state.preset = None
            self.transport.invalidate_sent(zone_id)
        if group is not None and report.get("online") is not False and not report.get("error"):
            self.bridge.update_all(self.zones, self.adapters, self.setup)
        self.panels.broadcast()

    def zone(self, zone_id: str) -> ZoneState:
        """Return a scene's state or raise NotFoundError."""
        if zone_id not in self.zones:
            raise NotFoundError("Unknown zone")
        return self.zones[zone_id]

    def revision(self, zone_id: str) -> int:
        """Return a scene's state revision."""
        return self.zones[zone_id].revision

    def set_time_error(self, zone_id: str, message: str) -> None:
        """Show a TIME schedule error on a scene and notify the panel."""
        self.zones[zone_id].errors.time = message
        self.panels.broadcast()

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
            self.bridge.update_status(
                state,
                adapter.group,
                self.setup.scene(zone_id).part_groups,
            )
            self.transport.disable_lamps(zone_id, newly_disabled)
        if self.demo or (isinstance(adapter, ZigbeeGroupAdapter) and not state.online):
            state.pending = False
        else:
            self.transport.changed(zone_id)
        self.panels.broadcast()
        return state

    @staticmethod
    def _validate_lamp_changes(state: ZoneState, changes: dict[str, Any]) -> list[str]:
        disabled = state.disabled
        try:
            if "disabled" in changes:
                disabled = normalize_disabled(state, changes.pop("disabled"))
            if "active" in changes:
                changes["active"] = normalize_active(state, changes["active"], disabled=disabled)
            if "lamps" in changes:
                changes["lamps"] = normalize_lamps(state, changes["lamps"])
            if "parts" in changes:
                changes["parts"] = normalize_parts(state, changes["parts"])
        except ValueError as error:
            raise InvalidInputError(str(error)) from error
        return disabled

    def _check_ready(self, zone_id: str, patch: ZonePatch) -> None:
        adapter = self.adapters[zone_id]
        if not self.demo and not self.mqtt_connected:
            raise ServiceUnavailableError("MQTT broker is unavailable")
        if not self.demo and isinstance(adapter, ZigbeeGroupAdapter):
            if patch.model_fields_set == {"disabled"}:
                if not self.bridge.online:
                    raise ServiceUnavailableError("Zigbee bridge is unavailable")
            elif not self.zones[zone_id].online:
                raise ServiceUnavailableError("Zigbee group is not ready")
