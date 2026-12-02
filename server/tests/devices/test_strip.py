import pytest

from shm.devices.strip import StripCommand, estimated_current_ma, render
from shm.devices.zones import ZoneState, apply_patch
from shm.devices.zones import initial_zones as zones_of
from tests.support.setup import ADAPTERS, SETUP

LEDS = SETUP.scene("strip_a").leds
CURRENT_LIMIT_MA = SETUP.scene("strip_a").current_limit_ma or 0


def initial_zones() -> dict[str, ZoneState]:
    return zones_of(SETUP)


def test_current_limit_at_full_white() -> None:
    command = StripCommand(power=True, hue=0, saturation=0, brightness=100)
    pixels = render(command, 0, LEDS, CURRENT_LIMIT_MA)
    assert len(pixels) == 432
    assert estimated_current_ma(pixels) <= CURRENT_LIMIT_MA
    assert 0 < pixels[0][0] < 255


def test_effects_have_distinct_frames() -> None:
    for effect in ("rainbow", "pulse", "chase"):
        command = StripCommand(power=True, effect=effect, velocity=80)
        assert render(command, 0, LEDS) != render(command, 1, LEDS)


def test_null_effect_clears_selection_and_renders_steady_color() -> None:
    state = initial_zones()["strip_a"]
    apply_patch(state, {"effect": "pulse"})
    apply_patch(state, {"effect": None})
    assert state.effect is None
    command = StripCommand.parse({**StripCommand().json(), "power": True, "effect": None})
    assert render(command, 0, LEDS) == render(command, 1, LEDS)


def test_off_command_blanks_every_pixel() -> None:
    assert set(render(StripCommand(power=False), 0, LEDS)) == {(0, 0, 0)}


def test_strip_command_rejects_invalid_data() -> None:
    payload = StripCommand().json()
    payload["brightness"] = 101
    try:
        StripCommand.parse(payload)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid command was accepted")


def test_fractional_values_survive_api_state_and_strip_command() -> None:
    state = initial_zones()["strip_a"]
    apply_patch(state, {"hue": 181.125, "saturation": 50.25, "brightness": 42.75, "velocity": 63.5})
    payload = ADAPTERS["strip_a"].payload(state)
    command = StripCommand.parse(payload)
    assert (command.hue, command.saturation, command.brightness, command.velocity) == (
        181.125,
        50.25,
        42.75,
        63.5,
    )
    assert state.json()["brightness"] == 42.75
    assert render(StripCommand(power=True, brightness=42.75), 0, LEDS) != render(
        StripCommand(power=True, brightness=43.75),
        0,
        LEDS,
    )


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), float("-inf"), 100.01])
def test_strip_command_rejects_invalid_fractional_values(bad: object) -> None:
    payload = StripCommand().json()
    payload["brightness"] = bad
    with pytest.raises(ValueError, match="brightness"):
        StripCommand.parse(payload)


def test_old_retained_strip_command_is_rejected() -> None:
    payload = StripCommand().json()
    payload["speed"] = payload.pop("velocity")
    with pytest.raises(ValueError, match="velocity"):
        StripCommand.parse(payload)


@pytest.mark.parametrize("effect", ["strobe", {"name": "pulse"}])
def test_strip_command_rejects_unsupported_effects(effect: object) -> None:
    with pytest.raises(ValueError, match="unknown effect"):
        StripCommand.parse({**StripCommand().json(), "effect": effect})
