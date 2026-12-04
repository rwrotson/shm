"""MQTT topic names shared by setup validation and the transport."""

ZIGBEE_BASE = "zigbee2mqtt"
BRIDGE_STATE = f"{ZIGBEE_BASE}/bridge/state"
BRIDGE_GROUPS = f"{ZIGBEE_BASE}/bridge/groups"
BRIDGE_DEVICES = f"{ZIGBEE_BASE}/bridge/devices"
BRIDGE_TOPICS = (BRIDGE_STATE, BRIDGE_GROUPS, BRIDGE_DEVICES)
GROUP_REQUEST_BASE = f"{ZIGBEE_BASE}/bridge/request/group"
GROUP_RESPONSE_BASE = f"{ZIGBEE_BASE}/bridge/response/group"
# Subscribed to receive the result of every group request.
GROUP_RESPONSES = f"{GROUP_RESPONSE_BASE}/#"
STRIP_BASE = "shm/strip"


def strip_prefix(scene_id: str) -> str:
    """Return the default topic prefix for a strip scene ID."""
    return f"{STRIP_BASE}/{scene_id}"


def command_topic(prefix: str) -> str:
    """Return the command topic for a device or scene prefix."""
    return f"{prefix}/set"


def strip_state_topic(prefix: str) -> str:
    """Return the state topic for a strip scene prefix."""
    return f"{prefix}/state"


def part_group_name(group: str, number: int) -> str:
    """Return the Zigbee2MQTT friendly name of a scene group's part group (number from 1)."""
    return f"{group}_part{number}"


def zigbee_state_topic(name: str) -> str:
    """Return the Zigbee2MQTT state topic for a friendly name."""
    return f"{ZIGBEE_BASE}/{name}"


def zigbee_command_topic(name: str) -> str:
    """Return the Zigbee2MQTT command topic for a group or lamp."""
    return command_topic(zigbee_state_topic(name))


def group_request_topic(operation: str) -> str:
    """Return the group request topic: `add`, `remove`, `members/add` or `members/remove`."""
    return f"{GROUP_REQUEST_BASE}/{operation}"


def is_group_response(topic: str) -> bool:
    """Whether a topic is one of the bridge's group responses."""
    return topic.startswith(f"{GROUP_RESPONSE_BASE}/")
