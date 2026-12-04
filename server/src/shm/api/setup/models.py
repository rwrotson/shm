from typing import Annotated, Self

from pydantic import (
    MISSING,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

from shm.core.config import Kind

Name = Annotated[StrictStr, Field(min_length=1)]


class SceneCreate(BaseModel):
    """A new empty scene; the id is derived from the name when omitted."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    kind: Kind
    id: StrictStr | None = None


class StripInput(BaseModel):
    """A strip of a strip scene and its LED count."""

    model_config = ConfigDict(extra="forbid")

    id: Name
    leds: StrictInt


class SceneEdit(BaseModel):
    """Changes to a scene's setup; omitted fields stay as they are."""

    model_config = ConfigDict(extra="forbid")

    name: Name | MISSING = MISSING
    # Zigbee lamp friendly names in MASK order.
    lamps: list[Name] | MISSING = MISSING
    strips: list[StripInput] | MISSING = MISSING
    # The partition of the scene's devices into 1-3 parts, as lamp names or strip ids.
    subscenes: list[list[Name]] | MISSING = MISSING
    # null removes the limit.
    current_limit_ma: StrictInt | MISSING | None = MISSING
    # Whether the power supply feeds this strip scene.
    psu: StrictBool | MISSING = MISSING

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        """Require at least one field."""
        if not self.model_fields_set:
            raise ValueError("at least one property is required")
        return self


class SceneOrder(BaseModel):
    """Every scene id in the new panel order."""

    model_config = ConfigDict(extra="forbid")

    ids: list[StrictStr]
