# What the agent needs of one strip scene in config/setup.toml (the server validates the file).

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StripScene:
    """A strip scene: its MQTT topic prefix, total LED count and current limit."""

    id: str
    prefix: str
    leds: int
    current_limit_ma: int | None

    @property
    def set_topic(self) -> str:
        """Topic of the scene's command."""
        return f"{self.prefix}/set"

    @property
    def state_topic(self) -> str:
        """Topic where the agent reports the scene's state."""
        return f"{self.prefix}/state"


def load_scene(path: str | Path, scene_id: str) -> StripScene:
    """Read a strip scene; raise KeyError if unknown, ValueError if it is not a strip."""
    with Path(path).open("rb") as file:
        data = tomllib.load(file)
    for raw in data.get("scenes", []):
        if raw.get("id") != scene_id:
            continue
        if raw.get("kind") != "strip":
            raise ValueError(f"scene {scene_id!r} is not a strip scene")
        return StripScene(
            id=scene_id,
            prefix=raw.get("topic") or f"shm/strip/{scene_id}",
            leds=sum(strip["leds"] for strip in raw["strips"]),
            current_limit_ma=raw.get("current_limit_ma"),
        )
    raise KeyError(scene_id)
