from typing import Annotated, Literal

from pydantic import MISSING, BaseModel, ConfigDict, Field, StrictBool, StrictInt

from shm.core.config import Kind
from shm.core.effects import Effect
from shm.services.library_models import SCHEDULE_TIME_PATTERN


class StripConfig(BaseModel):
    """The ID and LED count of an individual strip."""

    id: str
    leds: int


class StripSceneConfig(BaseModel):
    """The public setup of a strip scene: its total LED count, strips and optional current limit."""

    id: str
    name: str
    kind: Literal["strip"]
    devices: list[str]
    # The partition of the devices into 1-3 subscenes (one part with every device when not split).
    subscenes: list[list[str]]
    leds: int
    strips: list[StripConfig]
    current_limit_ma: int | None


class ZigbeeSceneConfig(BaseModel):
    """The public setup of a Zigbee scene."""

    id: str
    name: str
    kind: Literal["zigbee"]
    devices: list[str]
    # The partition of the lamps into 1-3 subscenes (one part with every lamp when not split).
    subscenes: list[list[str]]


SceneConfig = Annotated[StripSceneConfig | ZigbeeSceneConfig, Field(discriminator="kind")]


class PsuConfig(BaseModel):
    """The supply rating and the scenes it powers."""

    rating_ma: int
    meter_max_ma: int
    scenes: list[str]


class SetupConfig(BaseModel):
    """The setup used to draw the panel."""

    scenes: list[SceneConfig]
    psu: PsuConfig | None


class DeviceInfo(BaseModel):
    """A Zigbee light from the bridge and the scene that holds it (null when free).

    Demo mode lists the configured lamps with a null address and model.
    """

    name: str
    ieee: str | None
    model: str | None
    scene: str | None


class LampParameters(BaseModel):
    """A lamp's own parameters; absent fields follow the scene."""

    hue: float | MISSING = MISSING
    saturation: float | MISSING = MISSING
    brightness: float | MISSING = MISSING


class PartState(BaseModel):
    """One subscene's parameters; strip parts also carry the effect and Velocity."""

    hue: float
    saturation: float
    brightness: float
    effect: Effect | MISSING = MISSING
    velocity: float | MISSING = MISSING


class SceneState(BaseModel):
    """A full snapshot of one scene."""

    id: str
    name: str
    kind: Kind
    devices: list[str]
    active: list[str]
    disabled: list[str]
    lamps: dict[str, LampParameters]
    preset: int | None
    power: bool
    # One entry per subscene, in the order of the setup's `subscenes`.
    parts: list[PartState]
    online: bool
    pending: bool
    error: str | None
    revision: int


class PresetDevice(BaseModel):
    """One device's saved values; strips also carry `effect` and `velocity`."""

    hue: float
    saturation: float
    brightness: float
    effect: str | None = None
    velocity: float | None = None


class PresetState(BaseModel):
    """A saved scene: its power and the values of each device, in scene order."""

    power: bool
    devices: dict[str, PresetDevice]
    # Zigbee: the lit lamps (MASK), in scene order.
    active: list[str] | None = None


class PresetResponse(BaseModel):
    """A preset slot's name and saved state."""

    name: str | None
    state: PresetState


class LoadPresetAction(BaseModel):
    """Load a preset slot at the scheduled time."""

    model_config = ConfigDict(extra="forbid")

    preset: StrictInt


class PowerOffAction(BaseModel):
    """Switch the scene off at the scheduled time."""

    model_config = ConfigDict(extra="forbid")

    power: Literal[False]


class ScheduleEntryInput(BaseModel):
    """Fields for creating or replacing a TIME schedule entry."""

    model_config = ConfigDict(extra="forbid")

    time: str = Field(strict=True, min_length=5, max_length=5, pattern=SCHEDULE_TIME_PATTERN)
    days: list[StrictInt]
    action: LoadPresetAction | PowerOffAction
    enabled: StrictBool = True


class ScheduleEntry(BaseModel):
    """An entry in the public schedule."""

    id: str
    time: str
    days: list[int]
    action: LoadPresetAction | PowerOffAction
    enabled: bool


class LibraryState(BaseModel):
    """The public presets and schedule."""

    slots: int
    max_schedule: int
    name_length: int
    presets: dict[str, dict[str, PresetResponse]]
    schedule: dict[str, list[ScheduleEntry]]


class StateSync(BaseModel):
    """The server instance and publication number of a full state snapshot."""

    instance_id: str
    sequence: int


class StateResponse(BaseModel):
    """The complete HTTP state snapshot and the body of a WebSocket state frame."""

    zones: dict[str, SceneState]
    library: LibraryState
    mqtt_connected: bool
    sync: StateSync
