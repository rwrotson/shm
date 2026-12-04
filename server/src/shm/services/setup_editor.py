# Edits of the setup from the panel: each works on `Setup.to_data()` and validates the result with
# `parse_setup`, the same rules as the TOML file.

import re
from collections.abc import Collection
from typing import Any

from shm.core.config import ConfigError, Kind, Setup, parse_setup
from shm.core.errors import InvalidInputError, NotFoundError

_NOT_ID = re.compile(r"[^a-z0-9]+")


def scene_id_for(name: str, taken: Collection[str]) -> str:
    """Return a scene id from a name (`[a-z0-9_]`), with a numeric suffix when it is taken."""
    base = _NOT_ID.sub("_", name.lower()).strip("_") or "scene"
    candidate, number = base, 2
    while candidate in taken:
        candidate = f"{base}_{number}"
        number += 1
    return candidate


def create_scene(setup: Setup, name: str, kind: Kind, scene_id: str | None = None) -> Setup:
    """Add an empty scene at the end of the panel."""
    name = name.strip()
    if scene_id is None:
        scene_id = scene_id_for(name, [scene.id for scene in setup.scenes])
    data = setup.to_data()
    devices: dict[str, Any] = {"lamps": []} if kind == "zigbee" else {"strips": []}
    data["scenes"].append({"id": scene_id, "name": name, "kind": kind, **devices})
    return _parse(data)


def edit_scene(setup: Setup, scene_id: str, changes: dict[str, Any]) -> Setup:
    """Change a scene's name, lamps, strips, current limit or PSU feed.

    `current_limit_ma` None removes the limit. `psu` adds the strip scene to the power supply's
    scenes or removes it; a supply that feeds no scene stays so a scene can be put back on it.
    """
    data = setup.to_data()
    scene = _scene_data(data, scene_id)
    zigbee = scene["kind"] == "zigbee"
    for key in ("lamps",) if not zigbee else ("strips", "current_limit_ma", "psu"):
        if key in changes:
            kind = "Zigbee" if key == "lamps" else "strip"
            raise InvalidInputError(f"{key} is only available for {kind} scenes")
    if "name" in changes:
        scene["name"] = changes["name"].strip()
    before = _devices(scene)
    if "lamps" in changes:
        scene["lamps"] = list(changes["lamps"])
    _edit_strips(scene, changes)
    _edit_subscenes(scene, before, changes.get("subscenes"))
    if "psu" in changes:
        _feed(data, scene_id, fed=changes["psu"])
    return _parse(data)


def _devices(scene: dict[str, Any]) -> list[str]:
    if scene["kind"] == "zigbee":
        return list(scene["lamps"])
    return [strip["id"] for strip in scene["strips"]]


def _edit_subscenes(
    scene: dict[str, Any],
    before: list[str],
    given: list[list[str]] | None,
) -> None:
    """Keep the partition consistent with the devices unless the change gives a new one.

    Removed devices drop out of their part, parts left empty vanish, and new devices join part 1.
    """
    if given is not None:
        scene["subscenes"] = [list(part) for part in given]
        return
    parts: list[list[str]] | None = scene.get("subscenes")
    if parts is None:
        return
    devices = _devices(scene)
    kept = [[device for device in part if device in devices] for part in parts]
    kept = [part for part in kept if part]
    added = [device for device in devices if device not in before]
    if added and kept:
        kept[0].extend(added)
    if len(kept) > 1:
        scene["subscenes"] = kept
    else:
        scene.pop("subscenes")


def _edit_strips(scene: dict[str, Any], changes: dict[str, Any]) -> None:
    if "strips" in changes:
        scene["strips"] = [
            {"id": strip["id"], "leds": strip["leds"]} for strip in changes["strips"]
        ]
    if "current_limit_ma" in changes:
        scene.pop("current_limit_ma", None)
        if changes["current_limit_ma"] is not None:
            scene["current_limit_ma"] = changes["current_limit_ma"]


def delete_scene(setup: Setup, scene_id: str) -> Setup:
    """Remove a scene and its place in the power supply's scenes."""
    data = setup.to_data()
    scene = _scene_data(data, scene_id)
    data["scenes"].remove(scene)
    if "psu" in data:
        _feed(data, scene_id, fed=False)
    return _parse(data)


def reorder(setup: Setup, ids: list[str]) -> Setup:
    """Put the scenes in a new panel order; `ids` must name every scene once."""
    data = setup.to_data()
    scenes = {scene["id"]: scene for scene in data["scenes"]}
    if len(ids) != len(scenes) or set(ids) != set(scenes):
        raise InvalidInputError("ids must list every scene once")
    data["scenes"] = [scenes[scene_id] for scene_id in ids]
    return _parse(data)


def _scene_data(data: dict[str, Any], scene_id: str) -> dict[str, Any]:
    scenes: list[dict[str, Any]] = data["scenes"]
    for scene in scenes:
        if scene["id"] == scene_id:
            return scene
    raise NotFoundError("Unknown scene")


def _feed(data: dict[str, Any], scene_id: str, *, fed: bool) -> None:
    psu = data.get("psu")
    if psu is None:
        if fed:
            raise InvalidInputError("The setup has no power supply")
        return
    scenes = [fed_id for fed_id in psu["scenes"] if fed_id != scene_id]
    if fed:
        scenes.append(scene_id)
    psu["scenes"] = scenes


def _parse(data: dict[str, Any]) -> Setup:
    try:
        return parse_setup(data)
    except ConfigError as error:
        raise InvalidInputError(str(error)) from error
