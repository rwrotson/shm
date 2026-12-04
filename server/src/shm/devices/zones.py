from dataclasses import asdict, dataclass, field, replace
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


# Fields of a subscene (part); strip parts also take `effect` and `velocity`.
DEFAULT_HUE = 30.0
DEFAULT_SATURATION = 100.0
DEFAULT_BRIGHTNESS = 60.0
DEFAULT_VELOCITY = 50.0
PART_FIELDS = ("hue", "saturation", "brightness", "effect", "velocity")
STRIP_ONLY_FIELDS = ("effect", "velocity")


class PartPatch(BaseModel):
    """A change to one part's parameters; unset fields stay as they are, `effect: null` clears."""

    model_config = ConfigDict(extra="forbid")

    hue: PatchHue | MISSING = MISSING
    saturation: PatchPercent | MISSING = MISSING
    brightness: PatchPercent | MISSING = MISSING
    effect: Effect | MISSING = MISSING
    velocity: PatchPercent | MISSING = MISSING


class ZonePatch(BaseModel):
    """A change to a scene's parameters; unset fields stay as they are."""

    model_config = ConfigDict(extra="forbid")

    power: bool | MISSING = MISSING
    # Changes by part number ("1" is the first subscene), merged field by field.
    parts: dict[str, PartPatch] | MISSING = MISSING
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
class Part:
    """The parameters of one subscene (part) of a scene; Zigbee parts ignore effect and Velocity."""

    hue: float = DEFAULT_HUE
    saturation: float = DEFAULT_SATURATION
    brightness: float = DEFAULT_BRIGHTNESS
    effect: Effect = None
    velocity: float = DEFAULT_VELOCITY

    def json(self, kind: Kind) -> dict[str, Any]:
        """Return the part as sent to the panel: strip parts also carry effect and Velocity."""
        public = asdict(self)
        if kind != "strip":
            for key in STRIP_ONLY_FIELDS:
                del public[key]
        return public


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
    # One entry per subscene, in the order of the setup's `subscenes`.
    parts: list[Part] = field(default_factory=lambda: [Part()])
    online: bool = False
    pending: bool = False
    revision: int = 0
    errors: ZoneErrors = field(default_factory=ZoneErrors)
    # The devices of each part (internal; the panel reads them from the setup). Empty: one part
    # with every device.
    part_devices: list[list[str]] = field(default_factory=list)

    def members(self) -> list[list[str]]:
        """Return the devices of each part."""
        return self.part_devices or [self.devices]

    def part_of(self, device: str) -> int:
        """Return the index of the part holding a device (0 for an unknown one)."""
        for index, devices in enumerate(self.members()):
            if device in devices:
                return index
        return 0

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
        del public["part_devices"]
        public["parts"] = [part.json(self.kind) for part in self.parts]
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
            parts=[Part() for _ in scene.parts],
            part_devices=[list(part) for part in scene.parts],
        )
        for scene in setup.scenes
    }


def carry_over(state: ZoneState, previous: ZoneState) -> None:
    """Keep a rebuilt scene's power, parameters, MASK and lamp values from its previous state.

    Parts carry over by index; a new part takes the values of part 1. Lamps new to the scene start
    lit; values of lamps that left it are dropped. The preset marker stays only while the scene's
    devices are unchanged.
    """
    if previous.kind != state.kind:
        return
    state.power = previous.power
    state.parts = [
        replace(previous.parts[index] if index < len(previous.parts) else previous.parts[0])
        for index in range(len(state.parts))
    ]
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


def normalize_parts(
    state: ZoneState,
    parts: dict[str, dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Validate part changes by part number ("1" first) and return them by part index."""
    out: dict[int, dict[str, Any]] = {}
    for number, values in parts.items():
        if not (number.isascii() and number.isdigit() and 1 <= int(number) <= len(state.parts)):
            raise ValueError(f"Unknown part: {number}")
        if state.kind != "strip" and any(key in values for key in STRIP_ONLY_FIELDS):
            raise ValueError("Effects are only available for strip scenes")
        out[int(number) - 1] = values
    return out


def effective(
    state: ZoneState,
    device: str | None = None,
    part: int = 0,
) -> tuple[float, float, float]:
    """Return the hue, saturation and brightness of a lamp: its part's, then its own values.

    Without `device`, return the values of the part with index `part`.
    """
    if device is not None:
        part = state.part_of(device)
    values = state.lamps.get(device, {}) if device is not None else {}
    base = state.parts[part]
    return (
        values.get("hue", base.hue),
        values.get("saturation", base.saturation),
        values.get("brightness", base.brightness),
    )


def set_disabled(state: ZoneState, disabled: list[str]) -> None:
    """Disable devices; a disabled lamp also leaves the mask."""
    state.disabled = disabled
    state.active = [device for device in state.active if device not in disabled]


def apply_patch(state: ZoneState, patch: dict[str, Any]) -> None:
    """Apply validated changes; the scene waits for its transport report."""
    for key, value in patch.items():
        if key == "parts":
            for index, values in value.items():
                for name, item in values.items():
                    setattr(state.parts[index], name, item)
        elif value is not None:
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


class StripValuesReport(ReportColor, total=False):
    """One strip's values in a strip scene report, in native panel units."""

    brightness: Percent
    effect: Effect
    velocity: Percent


class StripReport(ReportHealth, total=False):
    """Recognized telemetry from a strip scene: power and each strip's values by strip id."""

    power: bool
    strips: dict[str, StripValuesReport]


class _Values(TypedDict, total=False):
    """A validated report in panel units: health, power and values by part index."""

    online: bool
    error: str | None
    power: bool
    parts: dict[int, dict[str, Any]]


_ZIGBEE_REPORT = TypeAdapter(ZigbeeReport)
_STRIP_REPORT = TypeAdapter(StripReport)


def _health(report: ReportHealth) -> _Values:
    values: _Values = {}
    if "online" in report:
        values["online"] = report["online"]
    if "error" in report:
        values["error"] = report["error"]
    return values


def _zigbee_part_values(part: Part, report: ZigbeeReport) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if "brightness" in report:
        level = report["brightness"]
        # A Zigbee level that the current percentage already maps to keeps its precision.
        if round(level) != zigbee_level(part.brightness):
            values["brightness"] = level * 100 / 254
    color = report.get("color", {})
    if "hue" in color:
        values["hue"] = color["hue"]
    if "saturation" in color:
        values["saturation"] = color["saturation"]
    return values


def _normalize_zigbee_report(state: ZoneState, report: ZigbeeReport, part: int | None) -> _Values:
    """Map a group report to the scene: the scene group's, or a part group's (`part`).

    A part group report sets only its part's values: the scene's power follows the scene group.
    With several parts the scene group's values describe no single part, so only its power counts.
    """
    values = _health(report)
    if part is not None:
        # Zigbee2MQTT keeps the last level while a group is OFF.
        if report.get("state") != "OFF":
            values["parts"] = {part: _zigbee_part_values(state.parts[part], report)}
        return values
    # At brightness 0 the server turns the lamps OFF: POWER stays on, and the level that
    # Zigbee2MQTT keeps while OFF does not move the fader back up.
    dark_off = (
        state.power
        and all(zigbee_dark(item.brightness) for item in state.parts)
        and report.get("state") == "OFF"
    )
    if "state" in report and not dark_off:
        values["power"] = report["state"] == "ON"
    if len(state.parts) == 1 and not dark_off:
        values["parts"] = {0: _zigbee_part_values(state.parts[0], report)}
    return values


def _normalize_strip_report(state: ZoneState, report: StripReport) -> _Values:
    """Map a strip report to the scene: each part takes the values of its first reported strip."""
    values = _health(report)
    if "power" in report:
        values["power"] = report["power"]
    strips = report.get("strips", {})
    parts: dict[int, dict[str, Any]] = {}
    for index, devices in enumerate(state.members()):
        reported = next((strips[device] for device in devices if device in strips), None)
        if reported is not None:
            parts[index] = dict(reported)
    values["parts"] = parts
    return values


def _apply_values(state: ZoneState, report: _Values, *, keep_power: bool) -> bool:
    changed = False
    if "power" in report and not keep_power and state.power != report["power"]:
        state.power = report["power"]
        changed = True
    for index, values in report.get("parts", {}).items():
        part = state.parts[index]
        for key in PART_FIELDS:
            if key in values and getattr(part, key) != values[key]:
                setattr(part, key, values[key])
                changed = True
    return changed


def apply_report(
    state: ZoneState,
    report: dict[str, Any],
    *,
    values: bool = True,
    keep_power: bool = False,
    part: int | None = None,
) -> bool | None:
    """Apply a report and return whether any managed values changed, or None if malformed.

    Without `values` only the scene's health is taken: the report may describe an earlier command
    than the one the server just sent, so its power and parameters would roll the scene back.
    `part` marks a Zigbee part group's report (the part's index).
    """
    try:
        parsed = (
            _normalize_zigbee_report(
                state,
                _ZIGBEE_REPORT.validate_python(report, strict=True),
                part,
            )
            if state.kind == "zigbee"
            else _normalize_strip_report(state, _STRIP_REPORT.validate_python(report, strict=True))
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
