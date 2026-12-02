from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from shm.core.config import Kind
from shm.core.effects import Effect
from shm.services.library import SCHEDULE_TIME_PATTERN


class StripConfig(BaseModel):
    """The ID and LED count of an individual strip."""

    id: str
    leds: int


class SceneConfig(BaseModel):
    """The public setup of one scene."""

    id: str
    name: str
    kind: Kind
    devices: list[str]
    leds: int | None = None
    strips: list[StripConfig] | None = None
    current_limit_ma: int | None = None


class PsuConfig(BaseModel):
    """The supply rating and the scenes it powers."""

    rating_ma: int
    meter_max_ma: int
    scenes: list[str]


class SetupConfig(BaseModel):
    """The setup used to draw the panel."""

    scenes: list[SceneConfig]
    psu: PsuConfig | None


class SceneState(BaseModel):
    """A full snapshot of one scene."""

    id: str
    name: str
    kind: Kind
    devices: list[str]
    active: list[str]
    disabled: list[str]
    preset: int | None
    power: bool
    hue: float
    saturation: float
    brightness: float
    effect: Effect
    velocity: float
    online: bool
    pending: bool
    error: str | None
    revision: int


class PresetState(BaseModel):
    """Saved parameters, with additional fields depending on the scene kind."""

    power: bool
    hue: float
    saturation: float
    brightness: float
    effect: str | None = None
    velocity: float | None = None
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

    @model_validator(mode="before")
    @classmethod
    def ignore_body_id(cls, values: object) -> object:
        """Allow older clients to send an entry ID; the server controls its identity."""
        if isinstance(values, dict) and "id" in values:
            return {key: value for key, value in values.items() if key != "id"}
        return values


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
