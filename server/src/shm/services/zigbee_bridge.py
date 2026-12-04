from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from shm.core.config import Scene, Setup
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS
from shm.devices.adapters import LightAdapter, ZigbeeGroupAdapter
from shm.devices.zones import ZoneState


@dataclass(frozen=True)
class BridgeDevice:
    """A device from the bridge's `bridge/devices` list."""

    ieee: str
    name: str
    model: str | None
    # Whether Zigbee2MQTT exposes a light on it.
    light: bool


class ZigbeeBridge:
    """The Zigbee2MQTT bridge's state, group and device lists, and Zigbee group readiness."""

    def __init__(self) -> None:
        self.online = False
        self.group_members: dict[str, list[str | None]] | None = None
        self.device_names: dict[str, str] | None = None
        self.devices: list[BridgeDevice] | None = None

    def handle(self, topic: str, report: object) -> bool:
        """Store a `bridge/groups` or `bridge/devices` list; return whether the topic was one."""
        if topic == BRIDGE_GROUPS:
            self.group_members = read_group_members(report)
            return True
        if topic == BRIDGE_DEVICES:
            self.devices = read_devices(report)
            self.device_names = _names(self.devices)
            return True
        return False

    def reset(self) -> None:
        """Forget both lists until the bridge publishes them again."""
        self.group_members = None
        self.device_names = None
        self.devices = None

    def light_devices(self) -> list[BridgeDevice] | None:
        """Return the devices with a light, or None until the bridge lists its devices."""
        if self.devices is None:
            return None
        return [device for device in self.devices if device.light]

    def update_all(
        self,
        zones: Mapping[str, ZoneState],
        adapters: Mapping[str, LightAdapter],
        setup: Setup,
    ) -> None:
        """Recheck the readiness of every Zigbee group scene."""
        for zone_id, adapter in adapters.items():
            if isinstance(adapter, ZigbeeGroupAdapter):
                self.update_scene(zones[zone_id], adapter, setup.scene(zone_id))

    def update_scene(self, zone: ZoneState, adapter: ZigbeeGroupAdapter, scene: Scene) -> None:
        """Recheck the readiness of one Zigbee group scene."""
        self.update_status(zone, adapter.group, scene.part_groups)

    def update_status(
        self,
        zone: ZoneState,
        group: str,
        parts: Sequence[tuple[str, Sequence[str]]] = (),
    ) -> None:
        """Set a Zigbee scene online when its group, and each part group, hold exactly the
        enabled lamps. `parts` lists the part groups and their lamps (none for an unsplit scene).
        """
        zone.online = False
        zone.errors.status = None
        zone.errors.group = None
        if not zone.devices:
            zone.errors.group = "Scene has no lamps"
            return
        if not self.online or self.group_members is None or self.device_names is None:
            return
        error = self._group_error(group, zone.devices, zone.disabled)
        for number, (part_group, lamps) in enumerate(parts, start=1):
            if error is not None:
                break
            part_error = self._group_error(part_group, lamps, zone.disabled)
            if part_error is not None:
                error = f"Part {number} group: {part_error}"
        zone.errors.group = error
        zone.online = error is None

    def _group_error(
        self,
        group: str,
        devices: Sequence[str],
        disabled: Collection[str],
    ) -> str | None:
        """Return why the group does not hold exactly the enabled devices, or None."""
        members = (self.group_members or {}).get(group)
        if members is None:
            return "Zigbee group is missing"
        device_names = self.device_names or {}
        names = {device_names.get(address) if address is not None else None for address in members}
        if names.difference(devices):
            return "Zigbee group has unexpected members"
        enabled = set(devices).difference(disabled)
        count = len(enabled.intersection(names))
        if count < len(enabled):
            return f"Bulbs in group: {count}/{len(enabled)}"
        return None


def read_group_members(report: object) -> dict[str, list[str | None]] | None:
    """Return each group's member IEEE addresses from a `bridge/groups` list."""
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


def read_devices(report: object) -> list[BridgeDevice] | None:
    """Return the devices of a `bridge/devices` list, their models and which are lights."""
    if not isinstance(report, list):
        return None
    devices = []
    for device in report:
        if not isinstance(device, dict):
            continue
        address, name = device.get("ieee_address"), device.get("friendly_name")
        if not isinstance(address, str) or not isinstance(name, str):
            continue
        definition = device.get("definition")
        if not isinstance(definition, dict):
            definition = {}
        model = definition.get("model")
        exposes = definition.get("exposes")
        light = isinstance(exposes, list) and any(
            isinstance(expose, dict) and expose.get("type") == "light" for expose in exposes
        )
        devices.append(
            BridgeDevice(address, name, model if isinstance(model, str) else None, light),
        )
    return devices


def _names(devices: list[BridgeDevice] | None) -> dict[str, str] | None:
    if devices is None:
        return None
    return {device.ieee: device.name for device in devices}
