from collections.abc import Mapping

from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_GROUPS
from shm.devices.adapters import LightAdapter, ZigbeeGroupAdapter
from shm.devices.zones import ZoneState


class ZigbeeBridge:
    """The Zigbee2MQTT bridge's state, group and device lists, and Zigbee group readiness."""

    def __init__(self) -> None:
        self.online = False
        self.group_members: dict[str, list[str | None]] | None = None
        self.device_names: dict[str, str] | None = None

    def handle(self, topic: str, report: object) -> bool:
        """Store a `bridge/groups` or `bridge/devices` list; return whether the topic was one."""
        if topic == BRIDGE_GROUPS:
            self.group_members = read_group_members(report)
            return True
        if topic == BRIDGE_DEVICES:
            self.device_names = read_device_names(report)
            return True
        return False

    def reset(self) -> None:
        """Forget both lists until the bridge publishes them again."""
        self.group_members = None
        self.device_names = None

    def update_all(
        self,
        zones: Mapping[str, ZoneState],
        adapters: Mapping[str, LightAdapter],
    ) -> None:
        """Recheck the readiness of every Zigbee group scene."""
        for zone_id, adapter in adapters.items():
            if isinstance(adapter, ZigbeeGroupAdapter):
                self.update_status(zones[zone_id], adapter.group)

    def update_status(self, zone: ZoneState, group: str) -> None:
        """Set a Zigbee scene online when its group holds exactly its enabled lamps."""
        zone.online = False
        zone.errors.status = None
        zone.errors.group = None
        if not zone.devices:
            zone.errors.group = "Scene has no lamps"
            return
        if not self.online or self.group_members is None or self.device_names is None:
            return
        members = self.group_members.get(group)
        if members is None:
            zone.errors.group = "Zigbee group is missing"
            return
        names = {
            self.device_names.get(address) if address is not None else None for address in members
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


def read_device_names(report: object) -> dict[str, str] | None:
    """Return friendly names by IEEE address from a `bridge/devices` list."""
    if not isinstance(report, list):
        return None
    names: dict[str, str] = {}
    for device in report:
        if isinstance(device, dict):
            address, name = device.get("ieee_address"), device.get("friendly_name")
            if isinstance(address, str) and isinstance(name, str):
                names[address] = name
    return names
