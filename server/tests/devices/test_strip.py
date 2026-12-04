from typing import Any

import pytest

from shm.devices.strip import (
    StripCommand,
    StripValues,
    estimated_current_ma,
    render,
    render_strip,
)
from shm.devices.zones import ZoneState, apply_patch
from shm.devices.zones import initial_zones as zones_of
from tests.support.setup import ADAPTERS, SETUP

LEDS = SETUP.scene("strip_a").leds
COUNTS = {strip.id: strip.leds for strip in SETUP.scene("strip_a").strips}
CURRENT_LIMIT_MA = SETUP.scene("strip_a").current_limit_ma or 0


def initial_zones() -> dict[str, ZoneState]:
    return zones_of(SETUP)


def command(power: bool = True, **values: Any) -> StripCommand:
    return StripCommand(power, {"strip_a_1": StripValues(**values)})


def payload(**values: Any) -> dict[str, Any]:
    return {"power": True, "strips": {"strip_a_1": {**StripValues().__dict__, **values}}}


def test_current_limit_at_full_white() -> None:
    pixels = render(command(hue=0, saturation=0, brightness=100), 0, COUNTS, CURRENT_LIMIT_MA)
    assert len(pixels) == 432
    assert estimated_current_ma(pixels) <= CURRENT_LIMIT_MA
    assert 0 < pixels[0][0] < 255


def test_effects_have_distinct_frames() -> None:
    for effect in ("rainbow", "pulse", "chase"):
        frames = command(effect=effect, velocity=80)
        assert render(frames, 0, COUNTS) != render(frames, 1, COUNTS)


def test_null_effect_clears_selection_and_renders_steady_color() -> None:
    state = initial_zones()["strip_a"]
    apply_patch(state, {"parts": {0: {"effect": "pulse"}}})
    apply_patch(state, {"parts": {0: {"effect": None}}})
    assert state.parts[0].effect is None
    steady = StripCommand.parse(payload(effect=None))
    assert render(steady, 0, COUNTS) == render(steady, 1, COUNTS)


def test_off_command_blanks_every_pixel() -> None:
    assert set(render(command(power=False), 0, COUNTS)) == {(0, 0, 0)}


def test_each_strip_renders_with_its_own_values_and_one_scene_limit() -> None:
    both = StripCommand(
        power=True,
        strips={
            "a": StripValues(brightness=100, saturation=0),
            "b": StripValues(brightness=0, effect="chase"),
        },
    )
    pixels = render(both, 0, {"a": 10, "b": 20, "missing": 5})
    assert len(pixels) == 35
    assert set(pixels[10:]) == {(0, 0, 0)}
    assert pixels[0] == (255, 255, 255)
    limited = render(both, 0, {"a": 10, "b": 20}, 100)
    assert estimated_current_ma(limited) <= 100
    assert render_strip(power=False, values=StripValues(), elapsed=0, count=3) == [(0, 0, 0)] * 3


def test_strip_command_rejects_invalid_data() -> None:
    with pytest.raises(ValueError, match="brightness"):
        StripCommand.parse(payload(brightness=101))
    for bad, message in (
        ([], "command must be an object"),
        ({"power": True}, "command must contain"),
        ({"power": 1, "strips": {}}, "power must be boolean"),
        ({"power": True, "strips": []}, "strips must be an object"),
    ):
        with pytest.raises(ValueError, match=message):
            StripCommand.parse(bad)
    with pytest.raises(ValueError, match="must be an object"):
        StripCommand.parse({"power": True, "strips": {"strip_a_1": 5}})


def test_fractional_values_survive_api_state_and_strip_command() -> None:
    state = initial_zones()["strip_a"]
    apply_patch(
        state,
        {
            "parts": {
                0: {"hue": 181.125, "saturation": 50.25, "brightness": 42.75, "velocity": 63.5},
            },
        },
    )
    parsed = StripCommand.parse(ADAPTERS["strip_a"].payload(state)).strips["strip_a_1"]
    assert (parsed.hue, parsed.saturation, parsed.brightness, parsed.velocity) == (
        181.125,
        50.25,
        42.75,
        63.5,
    )
    assert state.json()["parts"][0]["brightness"] == 42.75
    assert render(command(brightness=42.75), 0, COUNTS) != render(
        command(brightness=43.75),
        0,
        COUNTS,
    )


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), float("-inf"), 100.01])
def test_strip_command_rejects_invalid_fractional_values(bad: object) -> None:
    with pytest.raises(ValueError, match="brightness"):
        StripCommand.parse(payload(brightness=bad))


def test_old_retained_strip_command_is_rejected() -> None:
    old = {**StripValues().__dict__, "power": True}
    old["speed"] = old.pop("velocity")
    with pytest.raises(ValueError, match="strips"):
        StripCommand.parse(old)
    values = payload()
    values["strips"]["strip_a_1"]["speed"] = values["strips"]["strip_a_1"].pop("velocity")
    with pytest.raises(ValueError, match="velocity"):
        StripCommand.parse(values)


@pytest.mark.parametrize("effect", ["strobe", {"name": "pulse"}])
def test_strip_command_rejects_unsupported_effects(effect: object) -> None:
    with pytest.raises(ValueError, match="unknown effect"):
        StripCommand.parse(payload(effect=effect))
