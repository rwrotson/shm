from dataclasses import asdict, dataclass
from typing import Any, Protocol

from shm.core.config import Scene, Setup
from shm.core.mqtt_topics import (
    command_topic,
    strip_state_topic,
    zigbee_command_topic,
    zigbee_state_topic,
)
from shm.devices.raw_levels import RawLevels
from shm.devices.zones import ZoneState, effective, zigbee_dark, zigbee_level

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


def raw_on(payload: dict[str, Any], transition: float = 0.0) -> list[dict[str, Any]]:
    """Return a part group's power ON as a raw level command and a colour: 2 broadcasts, not 3.

    The raw `moveToLevelWithOnOff` switches the lamps on without the Tuya converter's read (see
    `level_command`); the colour follows, because these lamps ignore colour commands while OFF.
    Zigbee2MQTT does not see the raw command: the settle correction sends the level through it.
    """
    colour: dict[str, Any] = {k: payload[k] for k in ("color", "color_temp") if k in payload}
    return [level_command(payload["brightness"], transition), {**colour, "transition": transition}]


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

    @property
    def part_state_topics(self) -> tuple[str, ...]:
        """Topics where part groups report, in part order (Zigbee scenes with subscenes)."""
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


# One unit a Zigbee scene is commanded through: a group topic, its lamps and its part's index.
type Unit = tuple[str, list[str], int]


@dataclass(frozen=True)
class ZigbeeGroupAdapter:
    """A Zigbee2MQTT group whose lamps can also be addressed one by one (MASK).

    A scene split into subscenes has a group per part (`parts`: friendly names and lamps); each part
    then goes through its own group, and the scene group takes only the scene's OFF.
    """

    group: str
    parts: tuple[tuple[str, tuple[str, ...]], ...] = ()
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

    @property
    def part_state_topics(self) -> tuple[str, ...]:
        """State topics of the part groups, in part order (none without subscenes)."""
        return tuple(zigbee_state_topic(name) for name, _ in self.parts)

    def units(self, state: ZoneState) -> list[Unit]:
        """Return the groups the scene's parts go through: the scene group with one part."""
        if not self.parts:
            return [(self.topic, state.devices, 0)]
        return [
            (zigbee_command_topic(name), list(lamps), index)
            for index, (name, lamps) in enumerate(self.parts)
        ]

    def group_members(self) -> dict[str, list[str] | None]:
        """Return every group topic with its lamps; None for the scene group (every lamp)."""
        return {
            self.topic: None,
            **{zigbee_command_topic(name): list(lamps) for name, lamps in self.parts},
        }

    @staticmethod
    def lit(state: ZoneState, part: int = 0) -> bool:
        """Whether a part's lamps are on: powered, with a brightness above level 0."""
        return state.power and not zigbee_dark(state.parts[part].brightness)

    def payload(
        self,
        state: ZoneState,
        device: str | None = None,
        part: int = 0,
    ) -> dict[str, Any]:
        """Return a part's group command, or a lamp's command with its own parameters."""
        hue, saturation, brightness = effective(state, device, part)
        if not state.power or zigbee_dark(brightness):
            return {"state": "OFF"}
        return {
            "state": "ON",
            "brightness": zigbee_level(brightness),
            **(
                {"color_temp": color_temp(hue)}
                if saturation == 0
                else {"color": {"hue": hue, "saturation": saturation}}
            ),
            "transition": 0,
        }

    @staticmethod
    def _overridden(state: ZoneState, lamps: list[str]) -> bool:
        return state.power and any(
            state.lamps.get(device) for device in lamps if device in state.active
        )

    def overridden(self, state: ZoneState, part: int | None = None) -> bool:
        """Whether a powered scene (or its part) has a lit lamp with its own parameters."""
        return any(
            self._overridden(state, lamps)
            for _, lamps, index in self.units(state)
            if part is None or index == part
        )

    def _unit_per_lamp(self, state: ZoneState, lamps: list[str], part: int) -> bool:
        return (
            any(device in state.disabled for device in lamps)
            or (self.lit(state, part) and any(device not in state.active for device in lamps))
            or self._overridden(state, lamps)
        )

    def per_lamp(self, state: ZoneState, part: int | None = None) -> bool:
        """Whether the scene (or its part) is commanded lamp by lamp rather than through a group."""
        return any(
            self._unit_per_lamp(state, lamps, index)
            for _, lamps, index in self.units(state)
            if part is None or index == part
        )

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]:
        """Return the group or per-lamp commands."""
        # A part goes through its group (the scene group with one part) when no lamp of it is
        # disabled or has its own parameters and the part is dark or every lamp of it is lit;
        # otherwise lamp by lamp, so masked lamps never flash on through a group ON, disabled
        # lamps get nothing and each lamp gets its own parameters. An off scene is one OFF to the
        # scene group, unless a lamp is disabled. Lamps use their config names as Zigbee2MQTT
        # friendly names.
        if not state.power:
            if not state.disabled:
                return [(self.topic, {"state": "OFF"})]
            return [
                (zigbee_command_topic(device), {"state": "OFF"})
                for device in state.devices
                if device not in state.disabled
            ]
        out: list[tuple[str, dict[str, Any]]] = []
        for topic, lamps, index in self.units(state):
            if not self._unit_per_lamp(state, lamps, index):
                out.append((topic, self.payload(state, part=index)))
                continue
            out += [
                (
                    zigbee_command_topic(device),
                    self.payload(state, device) if device in state.active else {"state": "OFF"},
                )
                for device in lamps
                if device not in state.disabled
            ]
        return out

    def commands(
        self,
        state: ZoneState,
        sent: Sent,
        transition: float = 0.0,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Return the changed parts of the group or per-lamp commands and record them."""
        groups = self.group_members()
        part_groups = {
            zigbee_command_topic(device): topic
            for topic, members in groups.items()
            if members is not None
            for device in members
        }
        out = []
        for topic, payload in self.messages(state):
            changes = zigbee_changes(sent.get(topic), payload, transition)
            if groups.get(topic) is not None and changes == [payload] and payload["state"] == "ON":
                changes = raw_on(payload, transition)
            out += [(topic, change) for change in changes]
            if topic in groups:
                # A group command reaches every member, and the scene group every part group.
                members = groups[topic]
                for device in state.devices if members is None else members:
                    sent[zigbee_command_topic(device)] = payload
                if members is None:
                    for part_topic in groups:
                        sent[part_topic] = payload
                else:
                    sent.pop(self.topic, None)
            else:
                # The members now differ, so the groups' last commands no longer describe them.
                sent.pop(self.topic, None)
                if topic in part_groups:
                    sent.pop(part_groups[topic], None)
            sent[topic] = payload
        return out

    def broadcasts(self, commands: list[tuple[str, dict[str, Any]]]) -> int:
        """Return the broadcasts of the group commands; lamp commands are unicast."""
        groups = self.group_members()
        return sum(zigbee_broadcasts(payload) for topic, payload in commands if topic in groups)

    def lit_topics(self, state: ZoneState) -> list[str]:
        """Return the topics that the scene's current commands switch on."""
        return [topic for topic, payload in self.messages(state) if payload["state"] == "ON"]

    def retarget(self, state: ZoneState, levels: RawLevels) -> None:
        """Carry a pending group level to its still-lit lamps when control becomes individual."""
        if levels:
            levels.retarget(
                {
                    topic: [
                        zigbee_command_topic(device)
                        for device in (state.devices if members is None else members)
                    ]
                    for topic, members in self.group_members().items()
                },
                self.lit_topics(state),
            )

    def settle(self, state: ZoneState, levels: RawLevels) -> list[tuple[str, dict[str, Any]]]:
        """Correct the cached brightness for topics whose raw level still matches the scene.

        Zigbee2MQTT does not see raw commands, so this updates its cached brightness (which its
        later reports carry) and retries a final value that the network dropped.
        """
        self.retarget(state, levels)
        return levels.corrections(
            {
                topic: payload["brightness"]
                for topic, payload in self.messages(state)
                if payload["state"] == "ON"
            },
        )


@dataclass(frozen=True)
class StripAdapter:
    """Publish one MQTT command for all strips in a scene, with each strip's part values."""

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
    def part_state_topics(self) -> tuple[str, ...]:
        """None: a strip scene reports on one topic."""
        return ()

    @property
    def state_topic(self) -> str:
        """Topic where the transport reports the scene's state."""
        return strip_state_topic(self.prefix)

    def payload(self, state: ZoneState) -> dict[str, Any]:
        """Return the strip command (see `StripCommand`): power and each strip's part values."""
        parts = [asdict(part) for part in state.parts]
        return {
            "power": state.power,
            "strips": {device: parts[state.part_of(device)] for device in state.devices},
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
    if scene.kind == "zigbee":
        return ZigbeeGroupAdapter(
            scene.topic,
            tuple((name, lamps) for name, lamps in scene.part_groups),
        )
    return StripAdapter(scene.topic)


def build_adapters(setup: Setup) -> dict[str, LightAdapter]:
    """Return each scene's adapter by scene id."""
    return {scene.id: adapter_for(scene) for scene in setup.scenes}
