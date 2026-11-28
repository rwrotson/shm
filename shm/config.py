"""The setup of one home: scenes, their devices and the strip power supply, read from TOML.

The code knows only scene kinds; IDs, names, topics, lamps and strips come from the config file.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "setup.toml"
KINDS = ("strip", "zigbee")
# The panel numbers scenes with the digit keys 1–9.
MAX_SCENES = 9
_ID = re.compile(r"^[a-z0-9_]+$")

Kind = Literal["strip", "zigbee"]


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Strip:
    id: str
    leds: int


@dataclass(frozen=True)
class Scene:
    id: str
    name: str
    kind: Kind
    # Zigbee: lamp friendly names in MASK order. Strip: strip IDs.
    devices: tuple[str, ...]
    # Zigbee: the group friendly name. Strip: the agent's topic prefix (<topic>/set, <topic>/state).
    topic: str
    strips: tuple[Strip, ...] = ()
    current_limit_ma: int | None = None

    @property
    def leds(self) -> int:
        return sum(strip.leds for strip in self.strips)


@dataclass(frozen=True)
class Psu:
    rating_ma: int
    meter_max_ma: int
    scenes: tuple[str, ...]


@dataclass(frozen=True)
class Setup:
    scenes: tuple[Scene, ...]
    psu: Psu | None

    def scene(self, scene_id: str) -> Scene:
        for scene in self.scenes:
            if scene.id == scene_id:
                return scene
        raise KeyError(scene_id)

    def public(self) -> dict[str, Any]:
        """What the panel needs to draw the setup."""
        return {
            "scenes": [
                {
                    "id": scene.id, "name": scene.name, "kind": scene.kind, "devices": list(scene.devices),
                    **({"leds": scene.leds, "current_limit_ma": scene.current_limit_ma} if scene.kind == "strip" else {}),
                }
                for scene in self.scenes
            ],
            "psu": None if self.psu is None else {
                "rating_ma": self.psu.rating_ma, "meter_max_ma": self.psu.meter_max_ma, "scenes": list(self.psu.scenes),
            },
        }


def load_setup(path: str | os.PathLike[str] | None = None) -> Setup:
    path = Path(path or os.getenv("SHM_CONFIG") or DEFAULT_PATH)
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{path}: {error}") from error
    try:
        return parse_setup(data)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from error


def parse_setup(data: dict[str, Any]) -> Setup:
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ConfigError("at least one [[scenes]] entry is required")
    if len(raw_scenes) > MAX_SCENES:
        raise ConfigError(f"at most {MAX_SCENES} scenes are supported, got {len(raw_scenes)}")
    scenes = tuple(_scene(raw) for raw in raw_scenes)
    _unique([scene.id for scene in scenes], "scene id")
    _unique([device for scene in scenes for device in scene.devices], "device")
    _unique([scene.topic for scene in scenes], "scene topic or group")
    psu = _psu(data["psu"], scenes) if "psu" in data else None
    return Setup(scenes, psu)


def _scene(raw: Any) -> Scene:
    if not isinstance(raw, dict):
        raise ConfigError("each scene must be a table")
    scene_id = _text(raw, "id", "scene")
    if not _ID.match(scene_id):
        raise ConfigError(f"scene id {scene_id!r} must use lowercase letters, digits and _")
    where = f"scene {scene_id}"
    name = _text(raw, "name", where)
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ConfigError(f"{where}: kind must be one of {', '.join(KINDS)}")
    if kind == "zigbee":
        _only(raw, {"id", "name", "kind", "group", "lamps"}, where)
        lamps = raw.get("lamps")
        if not isinstance(lamps, list) or not lamps or not all(isinstance(lamp, str) and lamp for lamp in lamps):
            raise ConfigError(f"{where}: lamps must be a non-empty list of names")
        _unique(lamps, f"{where} lamp")
        group = _text(raw, "group", where) if "group" in raw else scene_id
        return Scene(scene_id, name, "zigbee", tuple(lamps), group)
    _only(raw, {"id", "name", "kind", "topic", "current_limit_ma", "strips"}, where)
    raw_strips = raw.get("strips")
    if not isinstance(raw_strips, list) or not raw_strips:
        raise ConfigError(f"{where}: strips must be a non-empty list of {{ id, leds }}")
    strips = []
    for strip in raw_strips:
        if not isinstance(strip, dict) or set(strip) != {"id", "leds"}:
            raise ConfigError(f"{where}: each strip must be {{ id, leds }}")
        strips.append(Strip(_text(strip, "id", where), _positive(strip, "leds", where)))
    topic = _text(raw, "topic", where) if "topic" in raw else f"shm/strip/{scene_id}"
    limit = _positive(raw, "current_limit_ma", where) if "current_limit_ma" in raw else None
    return Scene(scene_id, name, "strip", tuple(strip.id for strip in strips), topic, tuple(strips), limit)


def _psu(raw: Any, scenes: tuple[Scene, ...]) -> Psu:
    if not isinstance(raw, dict):
        raise ConfigError("[psu] must be a table")
    _only(raw, {"rating_ma", "meter_max_ma", "scenes"}, "psu")
    rating = _positive(raw, "rating_ma", "psu")
    meter_max = _positive(raw, "meter_max_ma", "psu")
    if meter_max <= rating:
        raise ConfigError("psu: meter_max_ma must be above rating_ma")
    fed = raw.get("scenes")
    if not isinstance(fed, list) or not fed:
        raise ConfigError("psu: scenes must be a non-empty list of strip scene ids")
    _unique(fed, "psu scene")
    kinds = {scene.id: scene.kind for scene in scenes}
    for scene_id in fed:
        if kinds.get(scene_id) != "strip":
            raise ConfigError(f"psu: {scene_id!r} is not a strip scene")
    return Psu(rating, meter_max, tuple(fed))


def _text(raw: dict[str, Any], key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: {key} must be a non-empty string")
    return value


def _positive(raw: dict[str, Any], key: str, where: str) -> int:
    value = raw.get(key)
    if type(value) is not int or value <= 0:
        raise ConfigError(f"{where}: {key} must be a positive integer")
    return value


def _only(raw: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown key {unknown[0]}")


def _unique(values: list[str], what: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise ConfigError(f"duplicate {what} {value!r}")
        seen.add(value)
