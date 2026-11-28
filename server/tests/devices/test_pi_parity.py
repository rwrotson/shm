"""The Pi agent keeps its own copy of the strip renderer; these tests keep the copies equal."""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.devices.strip import StripCommand, render
from tests.support.setup import ADAPTERS, FIXTURE, SETUP

PI_SRC = Path(__file__).resolve().parents[3] / "pi" / "src" / "shm_pi"


def load_by_path(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"pi_parity_{name}", PI_SRC / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PI_STRIP = load_by_path("strip")
PI_SCENE = load_by_path("scene")

COMMANDS: list[dict[str, Any]] = [
    {"power": True, "hue": 30, "saturation": 100, "brightness": 60, "effect": None},
    {"power": True, "hue": 200, "saturation": 40, "brightness": 100, "effect": "solid"},
    {"power": True, "hue": 0, "saturation": 100, "brightness": 80, "effect": "rainbow"},
    {"power": True, "hue": 120, "saturation": 90, "brightness": 70, "effect": "pulse"},
    {"power": True, "hue": 300, "saturation": 100, "brightness": 100, "effect": "chase"},
    {"power": False, "hue": 30, "saturation": 100, "brightness": 60, "effect": "rainbow"},
]


@pytest.mark.parametrize("fields", COMMANDS)
@pytest.mark.parametrize("velocity", [0, 50, 100])
@pytest.mark.parametrize("elapsed", [0, 0.37, 12.5])
@pytest.mark.parametrize("limit", [None, 3000])
def test_render_matches_server(
    fields: dict[str, Any],
    velocity: int,
    elapsed: float,
    limit: int | None,
) -> None:
    payload = {**fields, "velocity": velocity}
    server = StripCommand.parse(payload)
    pi = PI_STRIP.StripCommand.parse(payload)
    assert pi.json() == server.json()
    assert PI_STRIP.render(pi, elapsed, 100, limit) == render(server, elapsed, 100, limit)


def test_parse_rejects_the_same_commands() -> None:
    bad = [{"speed": 1}, [], {**COMMANDS[0], "velocity": 50, "hue": 400}]
    for payload in bad:
        with pytest.raises(ValueError, match=r"."):
            StripCommand.parse(payload)
        with pytest.raises(ValueError, match=r"."):
            PI_STRIP.StripCommand.parse(payload)


@pytest.mark.parametrize("scene_id", ["strip_a", "strip_b"])
def test_scene_matches_server(scene_id: str) -> None:
    pi = PI_SCENE.load_scene(FIXTURE, scene_id)
    scene = SETUP.scene(scene_id)
    adapter = ADAPTERS[scene_id]
    assert pi.set_topic == adapter.topic
    assert pi.state_topic == adapter.state_topic
    assert (pi.leds, pi.current_limit_ma) == (scene.leds, scene.current_limit_ma)
