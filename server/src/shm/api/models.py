from typing import Literal

from pydantic import BaseModel

from shm.core.config import Kind


class SceneConfig(BaseModel):
    """The public setup of one scene."""

    id: str
    name: str
    kind: Kind
    devices: list[str]
    leds: int | None = None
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
    effect: str | None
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

    preset: int


class PowerOffAction(BaseModel):
    """Switch the scene off at the scheduled time."""

    power: Literal[False]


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
