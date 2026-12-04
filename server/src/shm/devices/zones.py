from dataclasses import asdict, dataclass, field
from typing import Annotated, Any, Literal, Self, TypedDict

from pydantic import (
    MISSING,
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from shm.core.config import Kind, Setup
from shm.core.effects import Effect

PatchHue = Annotated[StrictFloat, Field(ge=0, le=360, allow_inf_nan=False)]
PatchPercent = Annotated[StrictFloat, Field(ge=0, le=100, allow_inf_nan=False)]


class LampOverride(BaseModel):
    """A lamp's own parameters on top of its scene; unset fields follow the scene."""

    model_config = ConfigDict(extra="forbid")

    hue: PatchHue | MISSING = MISSING
    saturation: PatchPercent | MISSING = MISSING
    brightness: PatchPercent | MISSING = MISSING


# Fields a lamp may override, in the order of the scene's parameters.
LAMP_FIELDS = ("hue", "saturation", "brightness")


class ZonePatch(BaseModel):
    """A change to a scene's parameters; unset fields stay as they are."""

    model_config = ConfigDict(extra="forbid")

    power: bool | MISSING = MISSING
    hue: PatchHue | MISSING = MISSING
    saturation: PatchPercent | MISSING = MISSING
    brightness: PatchPercent | MISSING = MISSING
    effect: Effect = None
    velocity: PatchPercent | MISSING = MISSING
    active: list[str] | MISSING = MISSING
    disabled: list[str] | MISSING = MISSING
    # Every lamp override of a Zigbee scene: the map replaces the current one, `{}` resets all.
    lamps: dict[str, LampOverride] | MISSING = MISSING

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        """Require at least one field."""
        if not self.model_fields_set:
            raise ValueError("at least one property is required")
        return self


@dataclass
class ZoneErrors:
    """Independent sources for a scene's public error."""

    conf_off: str | None = None
    send: str | None = None
    time: str | None = None
    status: str | None = None
    sync: str | None = None
    group: str | None = None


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
    # Per-lamp parameters that replace the scene's (Zigbee); other lamps follow the scene.
    lamps: dict[str, dict[str, float]] = field(default_factory=dict)
    # The loaded preset slot, cleared on PATCH, a managed telemetry change, or slot deletion.
    preset: int | None = None
    power: bool = False
    hue: float = 30.0
    saturation: float = 100.0
    brightness: float = 60.0
    effect: Effect = None
    velocity: float = 50.0
    online: bool = False
    pending: bool = False
    revision: int = 0
    errors: ZoneErrors = field(default_factory=ZoneErrors)

    @property
    def error(self) -> str | None:
        """Return the error shown to the panel."""
        errors = self.errors
        return (
            errors.conf_off
            or errors.send
            or errors.time
            or errors.status
            or errors.sync
            or errors.group
        )

    def json(self) -> dict[str, Any]:
        """Return the state as sent to the panel."""
        public = asdict(self)
        del public["errors"]
        public["error"] = self.error
        return public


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


# Values a rebuilt runtime keeps for a scene with the same id and kind.
CARRIED_FIELDS = ("power", "hue", "saturation", "brightness", "effect", "velocity")


def carry_over(state: ZoneState, previous: ZoneState) -> None:
    """Keep a rebuilt scene's power, parameters, MASK and lamp values from its previous state.

    Lamps new to the scene start lit; values of lamps that left it are dropped. The preset marker
    stays only while the scene's devices are unchanged.
    """
    if previous.kind != state.kind:
        return
    for key in CARRIED_FIELDS:
        setattr(state, key, getattr(previous, key))
    state.active = [
        device
        for device in state.devices
        if device in previous.active or device not in previous.devices
    ]
    state.lamps = {
        device: dict(previous.lamps[device]) for device in state.devices if device in previous.lamps
    }
    if previous.devices == state.devices:
        state.preset = previous.preset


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


def normalize_lamps(
    state: ZoneState,
    lamps: dict[str, dict[str, float]],
) -> dict[str, dict[str, float]]:
    """Validate requested lamp overrides; drop empty ones and order them as the scene's devices."""
    if state.kind != "zigbee":
        raise ValueError("Lamp parameters are only available for Zigbee scenes")
    unknown = [device for device in lamps if device not in state.devices]
    if unknown:
        raise ValueError(f"Unknown lamp: {unknown[0]}")
    return {
        device: {key: lamps[device][key] for key in LAMP_FIELDS if key in lamps[device]}
        for device in state.devices
        if lamps.get(device)
    }


def effective(state: ZoneState, device: str | None = None) -> tuple[float, float, float]:
    """Return the hue, saturation and brightness of a lamp (the scene's without `device`)."""
    values = state.lamps.get(device, {}) if device is not None else {}
    return (
        values.get("hue", state.hue),
        values.get("saturation", state.saturation),
        values.get("brightness", state.brightness),
    )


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
    state.errors.time = None
    state.errors.status = None


def zigbee_level(brightness: float) -> int:
    """Return the Zigbee level (1-254) of a brightness in percent."""
    return max(1, round(brightness * 254 / 100))


def zigbee_dark(brightness: float) -> bool:
    """Whether a brightness rounds to Zigbee level 0, which the lamps get as OFF.

    Level 1, the lowest a lamp that is ON takes, still glows visibly on the Tuya TS0505B.
    """
    return round(brightness * 254 / 100) == 0


type Hue = Annotated[float, Field(ge=0, le=360, allow_inf_nan=False)]
type Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
type ZigbeeLevel = Annotated[float, Field(ge=0, le=254, allow_inf_nan=False)]


class ReportHealth(TypedDict, total=False):
    """Health fields shared by both scene protocols."""

    online: bool
    error: str | None


class ReportColor(TypedDict, total=False):
    """The managed components of a Zigbee2MQTT color report."""

    hue: Hue
    saturation: Percent


class ZigbeeReport(ReportHealth, total=False):
    """Recognized telemetry from a Zigbee group."""

    state: Literal["ON", "OFF"]
    brightness: ZigbeeLevel
    color: ReportColor


class StripReport(ReportHealth, ReportColor, total=False):
    """Recognized telemetry from a strip scene, in native panel units."""

    power: bool
    brightness: Percent
    effect: Effect
    velocity: Percent


_ZIGBEE_REPORT = TypeAdapter(ZigbeeReport)
_STRIP_REPORT = TypeAdapter(StripReport)


def _normalize_zigbee_report(state: ZoneState, report: ZigbeeReport) -> StripReport:
    values: StripReport = {}
    if "online" in report:
        values["online"] = report["online"]
    if "error" in report:
        values["error"] = report["error"]
    # At brightness 0 the server turns the lamps OFF: POWER stays on, and the level that
    # Zigbee2MQTT keeps while OFF does not move the fader back up.
    dark_off = state.power and zigbee_dark(state.brightness) and report.get("state") == "OFF"
    if "state" in report and not dark_off:
        values["power"] = report["state"] == "ON"
    if "brightness" in report and not dark_off:
        level = report["brightness"]
        # A Zigbee level that the current percentage already maps to keeps its precision.
        if round(level) != zigbee_level(state.brightness):
            values["brightness"] = level * 100 / 254
    color = report.get("color", {})
    if "hue" in color:
        values["hue"] = color["hue"]
    if "saturation" in color:
        values["saturation"] = color["saturation"]
    return values


def _apply_values(state: ZoneState, report: StripReport, *, keep_power: bool) -> bool:
    changed = False
    for key in ("power", "brightness", "hue", "saturation", "effect", "velocity"):
        if key in report:
            value = report[key]
            if (key != "power" or not keep_power) and getattr(state, key) != value:
                setattr(state, key, value)
                changed = True
    return changed


def apply_report(
    state: ZoneState,
    report: dict[str, Any],
    *,
    values: bool = True,
    keep_power: bool = False,
) -> bool | None:
    """Apply a report and return whether any managed values changed, or None if malformed.

    Without `values` only the scene's health is taken: the report may describe an earlier command
    than the one the server just sent, so its power and parameters would roll the scene back.
    """
    try:
        parsed = (
            _normalize_zigbee_report(state, _ZIGBEE_REPORT.validate_python(report, strict=True))
            if state.kind == "zigbee"
            else _STRIP_REPORT.validate_python(report, strict=True)
        )
    except ValidationError:
        return None

    state.pending = False
    if parsed.get("online") is False:
        state.online = False
    elif error := parsed.get("error"):
        state.errors.status = error
    else:
        state.online = True
        state.errors.status = None
        return values and _apply_values(state, parsed, keep_power=keep_power)
    return False
