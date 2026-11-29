from dataclasses import dataclass
from typing import Any, Protocol

from app.core.config import Scene, Setup
from app.devices.zones import ZoneState

# White at saturation 0: hue then sets the white LEDs' colour temperature in mired, warmest at hue 0
# and coolest at the top of the hue scale (MIDI position 127, 127 * 360 / 128 degrees). Zigbee2MQTT
# clamps the value to each lamp's own range.
WARMEST_MIRED = 500
COOLEST_MIRED = 153
HUE_TOP = 127 * 360 / 128


def color_temp(hue: float) -> int:
    """Return the colour temperature (mired) that `hue` selects for white."""
    share = min(max(hue / HUE_TOP, 0.0), 1.0)
    return round(WARMEST_MIRED - (WARMEST_MIRED - COOLEST_MIRED) * share)


class LightAdapter(Protocol):
    """How one scene's state reaches its devices over MQTT."""

    # Strips take effects and Velocity; their commands are retained and sent sooner.
    effects: bool
    flush_delay: float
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


@dataclass(frozen=True)
class ZigbeeGroupAdapter:
    """A Zigbee2MQTT group whose lamps can also be addressed one by one (MASK)."""

    group: str
    effects = False
    flush_delay = 0.1
    qos = 0
    retain = False

    @property
    def topic(self) -> str:
        """Topic of the scene's command."""
        return f"zigbee2mqtt/{self.group}/set"

    @property
    def state_topic(self) -> str:
        """Topic where the transport reports the scene's state."""
        return f"zigbee2mqtt/{self.group}"

    def payload(self, state: ZoneState) -> dict[str, Any]:
        """Return the group command."""
        if not state.power:
            return {"state": "OFF"}
        return {
            "state": "ON",
            "brightness": max(1, round(state.brightness * 254 / 100)),
            **(
                {"color_temp": color_temp(state.hue)}
                if state.saturation == 0
                else {"color": {"hue": state.hue, "saturation": state.saturation}}
            ),
            "transition": 0,
        }

    def per_lamp(self, state: ZoneState) -> bool:
        """Whether the scene is commanded lamp by lamp rather than through its group."""
        return bool(state.disabled) or (state.power and state.active != state.devices)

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
                f"zigbee2mqtt/{device}/set",
                lit if state.power and device in state.active else {"state": "OFF"},
            )
            for device in state.devices
            if device not in state.disabled
        ]


@dataclass(frozen=True)
class StripAdapter:
    """One command for every strip of the scene, read by the strip agent (`shm_pi.agent` in pi/)."""

    prefix: str
    effects = True
    flush_delay = 0.04
    qos = 1
    retain = True

    @property
    def topic(self) -> str:
        """Topic of the scene's command."""
        return f"{self.prefix}/set"

    @property
    def state_topic(self) -> str:
        """Topic where the transport reports the scene's state."""
        return f"{self.prefix}/state"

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


def adapter_for(scene: Scene) -> LightAdapter:
    """Return the transport adapter of a scene's kind."""
    return ZigbeeGroupAdapter(scene.topic) if scene.kind == "zigbee" else StripAdapter(scene.topic)


def build_adapters(setup: Setup) -> dict[str, LightAdapter]:
    """Return each scene's adapter by scene id."""
    return {scene.id: adapter_for(scene) for scene in setup.scenes}
