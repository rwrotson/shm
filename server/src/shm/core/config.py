# The setup of one home: scenes, their devices and the strip power supply.
# Read from setup.json in the data directory when the panel has saved one, otherwise from TOML.
# The code knows only scene kinds; IDs, names, topics, lamps and strips come from the config file.

import json
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from shm.core.files import atomic_write_json
from shm.core.mqtt_topics import (
    BRIDGE_TOPICS,
    command_topic,
    is_group_response,
    part_group_name,
    strip_prefix,
    strip_state_topic,
    zigbee_command_topic,
    zigbee_state_topic,
)

# The repository root: server/src/shm/core/config.py.
# Valid only in a checkout; the API image sets SHM_CONFIG and SHM_DATA_ROOT instead.
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_PATH = REPO_ROOT / "config" / "setup.toml"
# The setup saved by the panel, in the data directory next to library.json.
SETUP_FILE = "setup.json"
KINDS = ("strip", "zigbee")
# The panel numbers scenes with the digit keys 1–9.
MAX_SCENES = 9
# A scene splits into at most this many subscenes (parts), each with its own H/S/B.
MAX_PARTS = 3
_ID = re.compile(r"^[a-z0-9_]+$")

Kind = Literal["strip", "zigbee"]


class ConfigError(ValueError):
    """The server configuration is missing or invalid."""


@dataclass(frozen=True)
class Strip:
    """One addressable LED strip of a strip scene."""

    id: str
    leds: int


@dataclass(frozen=True)
class Scene:
    """One panel column: a Zigbee group or a set of strips driven together."""

    id: str
    name: str
    kind: Kind
    # Zigbee: lamp friendly names in MASK order. Strip: strip IDs.
    devices: tuple[str, ...]
    # Zigbee: the group friendly name. Strip: the scene topic prefix (<topic>/set, <topic>/state).
    topic: str
    strips: tuple[Strip, ...] = ()
    current_limit_ma: int | None = None
    # The partition of `devices` into 2..MAX_PARTS non-empty parts, each in scene order; empty
    # when the scene is not split (use `parts`).
    subscenes: tuple[tuple[str, ...], ...] = ()

    @property
    def parts(self) -> tuple[tuple[str, ...], ...]:
        """The effective partition of the devices: the subscenes, or all devices as one part."""
        return self.subscenes or (self.devices,)

    @property
    def part_groups(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Zigbee: each part's group friendly name and lamps; empty with fewer than two parts."""
        if self.kind != "zigbee":
            return ()
        return tuple(
            (part_group_name(self.topic, number), part)
            for number, part in enumerate(self.subscenes, start=1)
        )

    @property
    def leds(self) -> int:
        """Total LED count of the scene's strips."""
        return sum(strip.leds for strip in self.strips)


@dataclass(frozen=True)
class Psu:
    """The strip power supply shown in the panel's PSU meter."""

    rating_ma: int
    meter_max_ma: int
    scenes: tuple[str, ...]


@dataclass(frozen=True)
class Setup:
    """The scenes in panel order and the optional power supply."""

    scenes: tuple[Scene, ...]
    psu: Psu | None

    def scene(self, scene_id: str) -> Scene:
        """Return the scene with this id or raise KeyError."""
        for scene in self.scenes:
            if scene.id == scene_id:
                return scene
        raise KeyError(scene_id)

    def zigbee_groups(self) -> dict[str, tuple[str, tuple[str, ...]]]:
        """Every Zigbee2MQTT group the setup wants, in scene order: its scene id and lamps."""
        groups: dict[str, tuple[str, tuple[str, ...]]] = {}
        for scene in self.scenes:
            if scene.kind == "zigbee":
                groups[scene.topic] = (scene.id, scene.devices)
                for name, lamps in scene.part_groups:
                    groups[name] = (scene.id, lamps)
        return groups

    def public(self) -> dict[str, Any]:
        """What the panel needs to draw the setup."""
        return {
            "scenes": [
                {
                    "id": scene.id,
                    "name": scene.name,
                    "kind": scene.kind,
                    "devices": list(scene.devices),
                    "subscenes": [list(part) for part in scene.parts],
                    **(
                        {
                            "leds": scene.leds,
                            "strips": [
                                {"id": strip.id, "leds": strip.leds} for strip in scene.strips
                            ],
                            "current_limit_ma": scene.current_limit_ma,
                        }
                        if scene.kind == "strip"
                        else {}
                    ),
                }
                for scene in self.scenes
            ],
            "psu": None
            if self.psu is None
            else {
                "rating_ma": self.psu.rating_ma,
                "meter_max_ma": self.psu.meter_max_ma,
                "scenes": list(self.psu.scenes),
            },
        }

    def to_data(self) -> dict[str, Any]:
        """Return the setup in the shape of the TOML file, which `parse_setup` reads back."""
        data: dict[str, Any] = {"scenes": [_scene_data(scene) for scene in self.scenes]}
        if self.psu is not None:
            data["psu"] = {
                "rating_ma": self.psu.rating_ma,
                "meter_max_ma": self.psu.meter_max_ma,
                "scenes": list(self.psu.scenes),
            }
        return data


def _scene_data(scene: Scene) -> dict[str, Any]:
    data: dict[str, Any] = {"id": scene.id, "name": scene.name, "kind": scene.kind}
    if scene.kind == "zigbee":
        data |= {"group": scene.topic, "lamps": list(scene.devices)}
    else:
        data["topic"] = scene.topic
        if scene.current_limit_ma is not None:
            data["current_limit_ma"] = scene.current_limit_ma
        data["strips"] = [{"id": strip.id, "leds": strip.leds} for strip in scene.strips]
    if scene.subscenes:
        data["subscenes"] = [list(part) for part in scene.subscenes]
    return data


def load_setup(
    path: str | os.PathLike[str] | None = None,
    stored: Path | None = None,
) -> Setup:
    """Read and validate the setup.

    `stored` (setup.json saved by the panel) wins when it exists; otherwise the TOML file at
    `path` (config/setup.toml by default) gives the initial setup.
    """
    if stored is not None and stored.exists():
        return _load(stored, json.loads, json.JSONDecodeError)
    return _load(Path(path or DEFAULT_PATH), tomllib.loads, tomllib.TOMLDecodeError)


def _load(
    path: Path,
    parse: Callable[[str], object],
    decode_error: type[ValueError],
) -> Setup:
    try:
        data = parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, decode_error) as error:
        raise ConfigError(f"{path}: {error}") from error
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: the setup must be an object")
    try:
        return parse_setup(data)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from error


def save_setup(path: Path, setup: Setup) -> None:
    """Write the setup as setup.json; raises OSError when the write fails."""
    atomic_write_json(path, setup.to_data())


def parse_setup(data: dict[str, Any]) -> Setup:
    """Validate parsed TOML data."""
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ConfigError("at least one [[scenes]] entry is required")
    if len(raw_scenes) > MAX_SCENES:
        raise ConfigError(f"at most {MAX_SCENES} scenes are supported, got {len(raw_scenes)}")
    scenes = tuple(_scene(raw) for raw in raw_scenes)
    _unique([scene.id for scene in scenes], "scene id")
    _validate_mqtt_topics(scenes)
    _unique([device for scene in scenes for device in scene.devices], "device")
    psu = _psu(data["psu"], scenes) if "psu" in data else None
    return Setup(scenes, psu)


def _validate_mqtt_topics(scenes: tuple[Scene, ...]) -> None:
    owners = dict.fromkeys(BRIDGE_TOPICS, "Zigbee2MQTT bridge subscription")

    def claim(topic: str, owner: str) -> None:
        if "+" in topic or "#" in topic:
            raise ConfigError(f"MQTT topic {topic!r} for {owner} must not contain '+' or '#'")
        if is_group_response(topic):
            raise ConfigError(
                f"MQTT topic {topic!r} is shared by the Zigbee2MQTT group response "
                f"subscription and {owner}",
            )
        if topic in owners:
            raise ConfigError(f"MQTT topic {topic!r} is shared by {owners[topic]} and {owner}")
        owners[topic] = owner

    for scene in scenes:
        for topic, owner in _scene_topics(scene):
            claim(topic, owner)


def _scene_topics(scene: Scene) -> list[tuple[str, str]]:
    """The MQTT topics a scene uses, each with its owner for error messages."""
    owner = f"scene {scene.id!r}"
    if scene.kind == "strip":
        return [
            (command_topic(scene.topic), f"{owner} strip command"),
            (strip_state_topic(scene.topic), f"{owner} strip state"),
        ]
    groups = [(scene.topic, f"{owner} Zigbee group")]
    groups += [
        (name, f"{owner} part {number} Zigbee group")
        for number, (name, _) in enumerate(scene.part_groups, start=1)
    ]
    topics = []
    for name, label in groups:
        topics.append((zigbee_command_topic(name), f"{label} {name!r} command"))
        topics.append((zigbee_state_topic(name), f"{label} {name!r} state"))
    topics += [
        (zigbee_command_topic(lamp), f"{owner} Zigbee lamp {lamp!r} command")
        for lamp in scene.devices
    ]
    return topics


def _scene(raw: object) -> Scene:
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
    scene = (
        _zigbee_scene(raw, scene_id, name, where)
        if kind == "zigbee"
        else _strip_scene(raw, scene_id, name, where)
    )
    if "subscenes" not in raw:
        return scene
    return replace(scene, subscenes=_subscenes(raw["subscenes"], scene.devices, where))


def _subscenes(
    raw: object,
    devices: tuple[str, ...],
    where: str,
) -> tuple[tuple[str, ...], ...]:
    if not isinstance(raw, list) or not all(isinstance(part, list) for part in raw):
        raise ConfigError(f"{where}: subscenes must be a list of lists of device ids")
    if not 1 <= len(raw) <= MAX_PARTS:
        raise ConfigError(f"{where}: subscenes must have 1 to {MAX_PARTS} parts, got {len(raw)}")
    if not all(part for part in raw):
        raise ConfigError(f"{where}: a subscene must not be empty")
    placed = [device for part in raw for device in part]
    for device in placed:
        if device not in devices:
            raise ConfigError(f"{where}: subscenes name unknown device {device!r}")
    _unique(placed, f"{where} subscene device")
    missing = [device for device in devices if device not in placed]
    if missing:
        raise ConfigError(f"{where}: device {missing[0]!r} is in no subscene")
    if len(raw) == 1:
        return ()
    return tuple(tuple(device for device in devices if device in part) for part in raw)


def _zigbee_scene(raw: dict[str, Any], scene_id: str, name: str, where: str) -> Scene:
    _only(raw, {"id", "name", "kind", "group", "lamps", "subscenes"}, where)
    # A new scene starts without lamps; it stays offline until lamps are added.
    lamps = raw.get("lamps")
    if not isinstance(lamps, list) or not all(isinstance(lamp, str) and lamp for lamp in lamps):
        raise ConfigError(f"{where}: lamps must be a list of names")
    group = _text(raw, "group", where) if "group" in raw else scene_id
    return Scene(scene_id, name, "zigbee", tuple(lamps), group)


def _strip_scene(raw: dict[str, Any], scene_id: str, name: str, where: str) -> Scene:
    _only(raw, {"id", "name", "kind", "topic", "current_limit_ma", "strips", "subscenes"}, where)
    raw_strips = raw.get("strips")
    if not isinstance(raw_strips, list):
        raise ConfigError(f"{where}: strips must be a list of {{ id, leds }}")
    strips = []
    for strip in raw_strips:
        if not isinstance(strip, dict) or set(strip) != {"id", "leds"}:
            raise ConfigError(f"{where}: each strip must be {{ id, leds }}")
        strips.append(Strip(_text(strip, "id", where), _positive(strip, "leds", where)))
    topic = _text(raw, "topic", where) if "topic" in raw else strip_prefix(scene_id)
    limit = _positive(raw, "current_limit_ma", where) if "current_limit_ma" in raw else None
    return Scene(
        scene_id,
        name,
        "strip",
        tuple(strip.id for strip in strips),
        topic,
        tuple(strips),
        limit,
    )


def _psu(raw: object, scenes: tuple[Scene, ...]) -> Psu:
    if not isinstance(raw, dict):
        raise ConfigError("[psu] must be a table")
    _only(raw, {"rating_ma", "meter_max_ma", "scenes"}, "psu")
    rating = _positive(raw, "rating_ma", "psu")
    meter_max = _positive(raw, "meter_max_ma", "psu")
    if meter_max <= rating:
        raise ConfigError("psu: meter_max_ma must be above rating_ma")
    fed = raw.get("scenes")
    if not isinstance(fed, list):
        raise ConfigError("psu: scenes must be a list of strip scene ids")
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
