from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from shm.config import Kind, Scene, Setup


@dataclass
class ZoneState:
    id: str
    name: str
    kind: Kind
    devices: list[str]
    # Devices that light up while the scene is on (the panel's MASK); all of them by default.
    active: list[str] = field(default_factory=list)
    # Devices switched off in CONF: they get no commands and cannot be lit by MASK.
    disabled: list[str] = field(default_factory=list)
    # The preset slot last loaded, until the next change.
    preset: int | None = None
    power: bool = False
    hue: float = 30.0
    saturation: float = 100.0
    brightness: float = 60.0
    effect: str | None = None
    velocity: float = 50.0
    online: bool = False
    pending: bool = False
    error: str | None = None
    revision: int = 0

    def json(self) -> dict[str, Any]:
        return asdict(self)


def initial_zones(setup: Setup) -> dict[str, ZoneState]:
    return {
        scene.id: ZoneState(scene.id, scene.name, scene.kind, list(scene.devices), list(scene.devices))
        for scene in setup.scenes
    }


def normalize_active(state: ZoneState, active: list[str]) -> list[str]:
    """Validate a requested set of lit devices and return it in the scene's device order."""
    if state.kind != "zigbee":
        raise ValueError("Lamps are only selectable for Zigbee scenes")
    if len(set(active)) != len(active):
        raise ValueError("Duplicate lamp in active")
    unknown = [device for device in active if device not in state.devices]
    if unknown:
        raise ValueError(f"Unknown lamp: {unknown[0]}")
    off = [device for device in active if device in state.disabled]
    if off:
        raise ValueError(f"Lamp is disabled: {off[0]}")
    return [device for device in state.devices if device in active]


def normalize_disabled(state: ZoneState, disabled: list[str]) -> list[str]:
    """Validate a requested set of disabled devices and return it in the scene's device order."""
    if state.kind != "zigbee":
        raise ValueError("Devices can only be disabled in Zigbee scenes")
    if len(set(disabled)) != len(disabled):
        raise ValueError("Duplicate device in disabled")
    unknown = [device for device in disabled if device not in state.devices]
    if unknown:
        raise ValueError(f"Unknown device: {unknown[0]}")
    return [device for device in state.devices if device in disabled]


def set_disabled(state: ZoneState, disabled: list[str]) -> None:
    """Disable devices; a disabled lamp also leaves the mask."""
    state.disabled = disabled
    state.active = [device for device in state.active if device not in disabled]


class LightAdapter(Protocol):
    # Where commands go and where the transport reports the scene's state.
    topic: str
    state_topic: str
    # Strips take effects and Velocity; their commands are retained and sent sooner.
    effects: bool
    flush_delay: float
    qos: int
    retain: bool

    def payload(self, state: ZoneState) -> dict[str, Any]: ...

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]: ...


@dataclass(frozen=True)
class ZigbeeGroupAdapter:
    group: str
    effects = False
    flush_delay = 0.1
    qos = 0
    retain = False

    @property
    def topic(self) -> str:
        return f"zigbee2mqtt/{self.group}/set"

    @property
    def state_topic(self) -> str:
        return f"zigbee2mqtt/{self.group}"

    def payload(self, state: ZoneState) -> dict[str, Any]:
        if not state.power:
            return {"state": "OFF"}
        return {
            "state": "ON",
            "brightness": max(1, round(state.brightness * 254 / 100)),
            "color": {"hue": state.hue, "saturation": state.saturation},
            "transition": 0,
        }

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]:
        # Whole group when no lamp is disabled and the scene is off or every lamp is lit; otherwise lamp
        # by lamp, so masked lamps never flash on through a group ON and disabled lamps get nothing.
        # Lamps use their config names as Zigbee2MQTT friendly names.
        if not state.disabled and (not state.power or state.active == state.devices):
            return [(self.topic, self.payload(state))]
        lit = self.payload(state)
        return [
            (f"zigbee2mqtt/{device}/set", lit if state.power and device in state.active else {"state": "OFF"})
            for device in state.devices if device not in state.disabled
        ]


@dataclass(frozen=True)
class StripAdapter:
    """One command for every strip of the scene, read by the strip agent (`shm.pi_agent`)."""
    prefix: str
    effects = True
    flush_delay = 0.04
    qos = 1
    retain = True

    @property
    def topic(self) -> str:
        return f"{self.prefix}/set"

    @property
    def state_topic(self) -> str:
        return f"{self.prefix}/state"

    def payload(self, state: ZoneState) -> dict[str, Any]:
        return {
            "power": state.power,
            "hue": state.hue,
            "saturation": state.saturation,
            "brightness": state.brightness,
            "effect": state.effect,
            "velocity": state.velocity,
        }

    def messages(self, state: ZoneState) -> list[tuple[str, dict[str, Any]]]:
        return [(self.topic, self.payload(state))]


def adapter_for(scene: Scene) -> LightAdapter:
    return ZigbeeGroupAdapter(scene.topic) if scene.kind == "zigbee" else StripAdapter(scene.topic)


def build_adapters(setup: Setup) -> dict[str, LightAdapter]:
    return {scene.id: adapter_for(scene) for scene in setup.scenes}


def apply_patch(state: ZoneState, patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if value is not None or key == "effect":
            setattr(state, key, value)
    state.preset = None
    state.revision += 1
    state.pending = True
    state.error = None


def apply_report(state: ZoneState, report: dict[str, Any]) -> None:
    """Translate transport reports into the public zone state."""
    if "state" in report:
        state.power = report["state"] == "ON"
    if "power" in report:
        state.power = bool(report["power"])
    if "brightness" in report:
        value = report["brightness"]
        state.brightness = float(value) * 100 / 254 if "state" in report else float(value)
    color = report.get("color")
    if isinstance(color, dict):
        if "hue" in color:
            state.hue = float(color["hue"])
        if "saturation" in color:
            state.saturation = float(color["saturation"])
    for key in ("hue", "saturation", "effect", "velocity"):
        if key in report:
            setattr(state, key, float(report[key]) if key != "effect" else report[key])
    state.online = True
    state.pending = False
    state.error = None
