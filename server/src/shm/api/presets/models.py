from pydantic import BaseModel, ConfigDict


class PresetSave(BaseModel):
    """The body of a preset save: an optional slot name."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
