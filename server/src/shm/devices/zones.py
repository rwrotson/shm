import math
from dataclasses import asdict, dataclass, field
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shm.core.config import Kind, Setup


class ZonePatch(BaseModel):
    """A change to a scene's parameters; unset fields stay as they are."""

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
    def finite_number(cls, value: Any) -> float | None:  # noqa: ANN401 - raw request value
        """Accept only real ints and floats (not bools or strings) and store them as floats."""
        if value is None:
            return None
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("value must be a finite number")
        return float(value)

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        """Require at least one field."""
        if not self.model_fields_set:
            raise ValueError("at least one property is required")
        return self


@dataclass
class ZoneState:
    """The public state of one scene, as the panel shows it."""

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
        """Return the state as sent to the panel."""
        return asdict(self)


def initial_zones(setup: Setup) -> dict[str, ZoneState]:
    """Build every scene's state, off and with every lamp lit."""
    return {
        scene.id: ZoneState(
            scene.id,
            scene.name,
            scene.kind,
            list(scene.devices),
            list(scene.devices),
        )
        for scene in setup.scenes
    }


def normalize_active(
    state: ZoneState,
    active: list[str],
    *,
    disabled: list[str] | None = None,
) -> list[str]:
    """Validate a requested set of lit devices and return it in the scene's device order."""
    if state.kind != "zigbee":
        raise ValueError("Lamps are only selectable for Zigbee scenes")
    if len(set(active)) != len(active):
        raise ValueError("Duplicate lamp in active")
    unknown = [device for device in active if device not in state.devices]
    if unknown:
        raise ValueError(f"Unknown lamp: {unknown[0]}")
    excluded = state.disabled if disabled is None else disabled
    off = [device for device in active if device in excluded]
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


def apply_patch(state: ZoneState, patch: dict[str, Any]) -> None:
    """Apply validated changes; the scene waits for its transport report."""
    for key, value in patch.items():
        if value is not None or key == "effect":
            setattr(state, key, value)
    state.preset = None
    state.revision += 1
    state.pending = True
    state.error = None


def zigbee_level(brightness: float) -> int:
    """Return the Zigbee level (1-254) of a brightness in percent."""
    return max(1, round(brightness * 254 / 100))


def _apply_color(state: ZoneState, color: object) -> None:
    # Zigbee2MQTT reports hue and saturation under `color`.
    if isinstance(color, dict):
        if "hue" in color:
            state.hue = float(color["hue"])
        if "saturation" in color:
            state.saturation = float(color["saturation"])


def _apply_values(state: ZoneState, report: dict[str, Any]) -> None:
    if "state" in report:
        state.power = report["state"] == "ON"
    if "power" in report:
        state.power = bool(report["power"])
    if "brightness" in report:
        value = float(report["brightness"])
        if "state" not in report:
            state.brightness = value
        elif round(value) != zigbee_level(state.brightness):
            # A Zigbee level; one that the current value already maps to keeps its precision.
            state.brightness = value * 100 / 254
    _apply_color(state, report.get("color"))
    for key in ("hue", "saturation", "effect", "velocity"):
        if key in report:
            setattr(state, key, float(report[key]) if key != "effect" else report[key])


def apply_report(
    state: ZoneState,
    report: dict[str, Any],
    *,
    values: bool = True,
    keep_power: bool = False,
) -> bool:
    """Apply a report and return whether any managed values changed.

    Without `values` only the scene's health is taken: the report may describe an earlier command
    than the one the server just sent, so its power and parameters would roll the scene back.
    """
    changed = False
    if values:
        managed = ("power", "brightness", "hue", "saturation", "effect", "velocity")
        before = {key: getattr(state, key) for key in managed}
        power = state.power
        _apply_values(state, report)
        if keep_power:
            state.power = power
        changed = any(getattr(state, key) != value for key, value in before.items())
    state.online = True
    state.pending = False
    state.error = None
    return changed
