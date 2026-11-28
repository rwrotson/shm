from pathlib import Path

import pytest

from shm_pi.env import load_env
from shm_pi.scene import load_scene
from shm_pi.strip import StripCommand, estimated_current_ma, render

FIXTURE = Path(__file__).resolve().parents[2] / "server" / "tests" / "fixtures" / "setup.toml"
GOOD = {
    "power": True,
    "hue": 30,
    "saturation": 100,
    "brightness": 60,
    "effect": None,
    "velocity": 50,
}


def test_scene_defaults() -> None:
    scene = load_scene(FIXTURE, "strip_a")
    assert (scene.leds, scene.current_limit_ma) == (432, 8000)
    assert scene.set_topic == "shm/strip/strip_a/set"
    assert scene.state_topic == "shm/strip/strip_a/state"


def test_scene_explicit_topic_and_summed_strips() -> None:
    scene = load_scene(FIXTURE, "strip_b")
    assert (scene.leds, scene.current_limit_ma) == (600, None)
    assert scene.set_topic == "test/strip/bravo/set"


def test_scene_errors() -> None:
    with pytest.raises(KeyError):
        load_scene(FIXTURE, "nope")
    with pytest.raises(ValueError, match="not a strip"):
        load_scene(FIXTURE, "zigbee_a")


def test_env() -> None:
    env = load_env({"MQTT_HOST": "broker", "MQTT_PORT": "1884", "MQTT_USERNAME": ""})
    assert (env.mqtt_host, env.mqtt_port, env.mqtt_username) == ("broker", 1884, None)
    assert load_env({}).mqtt_port == 1883


def test_parse_accepts_and_floats() -> None:
    command = StripCommand.parse(GOOD)
    assert command.hue == 30.0
    assert isinstance(command.velocity, float)


def test_parse_rejects_old_speed_command() -> None:
    old = {k: v for k, v in GOOD.items() if k != "velocity"} | {"speed": 50}
    with pytest.raises(ValueError, match="must contain"):
        StripCommand.parse(old)


@pytest.mark.parametrize(
    "patch",
    [{"power": 1}, {"hue": 361}, {"brightness": float("nan")}, {"effect": "nope"}],
)
def test_parse_rejects_invalid(patch: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"."):
        StripCommand.parse(GOOD | patch)
    with pytest.raises(ValueError, match="object"):
        StripCommand.parse([])


def test_render_off_and_limit() -> None:
    assert render(StripCommand(), 0, 5) == [(0, 0, 0)] * 5
    white = StripCommand(power=True, saturation=0, brightness=100)
    pixels = render(white, 0, 432, 8000)
    assert len(pixels) == 432
    assert estimated_current_ma(pixels) <= 8000


def test_render_chase_lights_part_of_strip() -> None:
    frame = render(StripCommand(power=True, effect="chase"), 0, 100)
    lit = sum(1 for pixel in frame if pixel != (0, 0, 0))
    assert 0 < lit < 100
