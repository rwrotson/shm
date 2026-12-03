from dataclasses import dataclass
from typing import Any, Protocol

from shm.core.config import Scene, Setup
from shm.core.mqtt_topics import (
    command_topic,
    strip_state_topic,
    zigbee_command_topic,
    zigbee_state_topic,
)
from shm.devices.zones import ZoneState, zigbee_dark, zigbee_level

# White at saturation 0: hue then sets the white LEDs' colour temperature in mired, coolest at hue 0
# and warmest at the top of the hue scale (MIDI position 127, 127 * 360 / 128 degrees). Zigbee2MQTT
# clamps the value to each lamp's own range.
WARMEST_MIRED = 500
COOLEST_MIRED = 153
HUE_TOP = 127 * 360 / 128


# The last payload sent to each topic (`messages` form), so a change sends only what differs.
Sent = dict[str, dict[str, Any]]


def color_temp(hue: float) -> int:
    """Return the colour temperature (mired) that `hue` selects for white."""
    share = min(max(hue / HUE_TOP, 0.0), 1.0)
    return round(COOLEST_MIRED + (WARMEST_MIRED - COOLEST_MIRED) * share)


def level_command(brightness: int, transition: float = 0.0) -> dict[str, Any]:
    """Return a raw ZCL brightness command for Zigbee2MQTT's generic `command` converter.

    The Tuya TS0505B converter of Zigbee2MQTT reads the group's on/off state after every
    `brightness` command, a second broadcast that the coordinator cannot afford while a fader
    moves; the raw command skips it. The transition is at least 0.1 s, as that converter sends,
    because these lamps treat 0 as 1 s.
    """
    return {
        "command": {
            "cluster": "genLevelCtrl",
            "command": "moveToLevelWithOnOff",
            "payload": {
                "level": brightness,
                "transtime": max(1, round(transition * 10)),
                "optionsMask": 0,
                "optionsOverride": 0,
            },
        },
    }


def zigbee_broadcasts(payload: dict[str, Any]) -> int:
    """Return how many Zigbee broadcasts a group payload costs.

    A raw command is one. Through Zigbee2MQTT a colour is one, and power ON or brightness is a
    level command plus the Tuya converter's read of the group's state (see `level_command`); OFF
    is one.
    """
    if "command" in payload:
        return 1
    cost = 1 if "color" in payload or "color_temp" in payload else 0
    if "brightness" in payload or payload.get("state") == "ON":
        cost += 2
    elif payload.get("state") == "OFF":
        cost += 1
    return cost


def zigbee_changes(
    previous: dict[str, Any] | None,
    payload: dict[str, Any],
    transition: float = 0.0,
) -> list[dict[str, Any]]:
    """Return the commands that change a lamp or group from `previous` to `payload`.

    Only power changes send `state`, the whole payload (unknown before, or switching on);
    otherwise a changed colour and a changed brightness go out separately, each as one command
    that fades over `transition` seconds.
    """
    if previous == payload:
        return []
    if payload["state"] == "OFF":
        return [] if previous is not None and previous["state"] == "OFF" else [payload]
    if previous is None or previous["state"] != "ON":
        return [payload]
    out: list[dict[str, Any]] = []
    colour: dict[str, Any] = {
        key: payload[key] for key in ("color", "color_temp") if key in payload
    }
    if any(previous.get(key) != value for key, value in colour.items()):
        out.append({**colour, "transition": transition})
    if previous["brightness"] != payload["brightness"]:
        out.append(level_command(payload["brightness"], transition))
    return out


class LightAdapter(Protocol):
    """How one scene's state reaches its devices over MQTT."""

    # Strips take effects and Velocity; their commands are retained.
    effects: bool
    # Least time between two commands of a scene; Zigbee groups are further paced by the shared
    # broadcast window (`shm.services.pacing`). The last change always goes out.
    interval: float
    # How long after the last command the scene's own reports are stale: they may describe an
    # earlier command, so they do not overwrite the values the server set.
    hold: float
    # Whether every command is confirmed by a state report (otherwise the scene stops pending once
    # its commands are sent).
    reports: bool
    # When only the reserved broadcast is left, a change waits for the scene to be quiet this long
    # (the fader released) before spending it; see `shm.services.pacing`.
    quiet: float
    # Longest fade of a change; while commands are paced apart, each fades over the gap.
    max_transition: float
    qos: int
    retain: bool

    @property
    def topic(self) -> str:
        """Topic of the scene's command."""
        ...

    @property
    def state_topic(self) -> str:
        """Topic where the transport reports the scene's state."""
        ...

    def payload(self, state: ZoneState) -> dict[str, Any]:
        """Return the command for the whole scene."""
        ...

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]:
        """Return the (topic, payload) commands that bring the devices to the state."""
        ...

    def commands(
        self,
        state: ZoneState,
        sent: Sent,
        transition: float = 0.0,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Return only what must be sent after `sent` to reach the state, and record it there."""
        ...

    def broadcasts(self, commands: list[tuple[str, dict[str, Any]]]) -> int:
        """Return how many Zigbee broadcasts the commands cost."""
        ...


@dataclass(frozen=True)
class ZigbeeGroupAdapter:
    """A Zigbee2MQTT group whose lamps can also be addressed one by one (MASK)."""

    group: str
    effects = False
    # A group command is a Zigbee broadcast. The coordinator (EmberZNet 7.4 on the ZBDongle-E)
    # originates at most 9 broadcasts at a time and keeps each in its table for about 10.6 s
    # (measured 2026-11-29); more fail with BUSY. Every group shares this window: 8 entries over
    # 11 s, one left for Zigbee2MQTT's own broadcasts.
    broadcast_limit = 8
    broadcast_lifetime = 11.0
    interval = 0.4
    hold = 2.0
    reports = False
    settle_delay = 1.0
    quiet = 0.15
    max_transition = 2.0
    qos = 0
    retain = False

    @property
    def topic(self) -> str:
        """Topic of the scene's command."""
        return zigbee_command_topic(self.group)

    @property
    def state_topic(self) -> str:
        """Topic where the transport reports the scene's state."""
        return zigbee_state_topic(self.group)

    @staticmethod
    def lit(state: ZoneState) -> bool:
        """Whether the scene's lamps are on: powered, with a brightness above level 0."""
        return state.power and not zigbee_dark(state.brightness)

    def payload(self, state: ZoneState) -> dict[str, Any]:
        """Return the group command."""
        if not self.lit(state):
            return {"state": "OFF"}
        return {
            "state": "ON",
            "brightness": zigbee_level(state.brightness),
            **(
                {"color_temp": color_temp(state.hue)}
                if state.saturation == 0
                else {"color": {"hue": state.hue, "saturation": state.saturation}}
            ),
            "transition": 0,
        }

    def per_lamp(self, state: ZoneState) -> bool:
        """Whether the scene is commanded lamp by lamp rather than through its group."""
        return bool(state.disabled) or (self.lit(state) and state.active != state.devices)

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]:
        """Return the group or per-lamp commands."""
        # Whole group when no lamp is disabled and the scene is off or every lamp is lit; otherwise
        # lamp by lamp, so masked lamps never flash on through a group ON and disabled lamps get
        # nothing.
        # Lamps use their config names as Zigbee2MQTT friendly names.
        if not self.per_lamp(state):
            return [(self.topic, self.payload(state))]
        lit = self.payload(state)
        return [
            (
                zigbee_command_topic(device),
                lit if device in state.active else {"state": "OFF"},
            )
            for device in state.devices
            if device not in state.disabled
        ]

    def commands(
        self,
        state: ZoneState,
        sent: Sent,
        transition: float = 0.0,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Return the changed parts of the group or per-lamp commands and record them."""
        out = []
        for topic, payload in self.messages(state):
            changes = zigbee_changes(sent.get(topic), payload, transition)
            out += [(topic, change) for change in changes]
            if topic == self.topic:
                # A group command reaches every member.
                for device in state.devices:
                    sent[zigbee_command_topic(device)] = payload
            else:
                # The members now differ, so the group's last command no longer describes them.
                sent.pop(self.topic, None)
            sent[topic] = payload
        return out

    def broadcasts(self, commands: list[tuple[str, dict[str, Any]]]) -> int:
        """Return the broadcasts of the group commands; lamp commands are unicast."""
        return sum(zigbee_broadcasts(payload) for topic, payload in commands if topic == self.topic)

    @staticmethod
    def track_raw_brightness(
        pending: dict[str, int],
        commands: list[tuple[str, dict[str, Any]]],
    ) -> None:
        """Remember the last raw level until a regular brightness or OFF supersedes it."""
        for topic, payload in commands:
            if "command" in payload:
                pending[topic] = payload["command"]["payload"]["level"]
            elif "brightness" in payload or payload.get("state") == "OFF":
                pending.pop(topic, None)

    def retarget_pending_brightness(self, state: ZoneState, pending: dict[str, int]) -> None:
        """Carry a pending group level to the still-lit lamps when control becomes individual."""
        if pending:
            lit_topics = [
                topic for topic, payload in self.messages(state) if payload["state"] == "ON"
            ]
            if self.topic not in lit_topics:
                group_level = pending.pop(self.topic, None)
                if group_level is not None:
                    for topic in lit_topics:
                        pending.setdefault(topic, group_level)
            for topic in pending.keys() - lit_topics:
                del pending[topic]

    def settle(self, state: ZoneState, pending: dict[str, int]) -> list[tuple[str, dict[str, Any]]]:
        """Correct the cached brightness for topics whose raw level still matches the scene.

        Zigbee2MQTT does not see raw commands, so this updates its cached brightness (which its
        later reports carry) and retries a final value that the network dropped.
        """
        self.retarget_pending_brightness(state, pending)
        desired = zigbee_level(state.brightness)
        return [
            (topic, {"brightness": level, "transition": 0})
            for topic, level in pending.items()
            if level == desired
        ]


@dataclass(frozen=True)
class StripAdapter:
    """Publish one MQTT command for all strips in a scene."""

    prefix: str
    effects = True
    interval = 0.04
    hold = 0.5
    reports = True
    quiet = 0.0
    max_transition = 0.0
    qos = 1
    retain = True

    @property
    def topic(self) -> str:
        """Topic of the scene's command."""
        return command_topic(self.prefix)

    @property
    def state_topic(self) -> str:
        """Topic where the transport reports the scene's state."""
        return strip_state_topic(self.prefix)

    def payload(self, state: ZoneState) -> dict[str, Any]:
        """Return the strip command (see `StripCommand`)."""
        return {
            "power": state.power,
            "hue": state.hue,
            "saturation": state.saturation,
            "brightness": state.brightness,
            "effect": state.effect,
            "velocity": state.velocity,
        }

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]:
        """Return the one command for every strip."""
        return [(self.topic, self.payload(state))]

    def commands(
        self,
        state: ZoneState,
        sent: Sent,
        _transition: float = 0.0,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Return the whole strip command if it changed, and record it."""
        payload = self.payload(state)
        if sent.get(self.topic) == payload:
            return []
        sent[self.topic] = payload
        return [(self.topic, payload)]

    def broadcasts(self, _commands: list[tuple[str, dict[str, Any]]]) -> int:
        """Return 0: strip commands are not Zigbee broadcasts."""
        return 0


def adapter_for(scene: Scene) -> LightAdapter:
    """Return the transport adapter of a scene's kind."""
    return ZigbeeGroupAdapter(scene.topic) if scene.kind == "zigbee" else StripAdapter(scene.topic)


def build_adapters(setup: Setup) -> dict[str, LightAdapter]:
    """Return each scene's adapter by scene id."""
    return {scene.id: adapter_for(scene) for scene in setup.scenes}
