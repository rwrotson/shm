from pathlib import Path

import pytest

from shm.config import load_setup
from shm.domain import apply_patch, apply_report, build_adapters, initial_zones as zones_of, normalize_active
from shm.strip import StripCommand, estimated_current_ma, render

# An abstract test setup, independent of config/setup.toml: strip_a, strip_b, zigbee_a (group_a, 5 lamps),
# zigbee_b and zigbee_c (3 lamps each).
SETUP = load_setup(Path(__file__).parent / "fixtures" / "setup.toml")
ADAPTERS = build_adapters(SETUP)
LEDS = SETUP.scene("strip_a").leds
CURRENT_LIMIT_MA = SETUP.scene("strip_a").current_limit_ma


def initial_zones():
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


def test_zone_adapters_keep_device_protocols_separate() -> None:
    zones = initial_zones()
    apply_patch(zones["zigbee_a"], {"power": True, "hue": 120, "saturation": 40, "brightness": 50})
    topic = ADAPTERS["zigbee_a"].topic
    payload = ADAPTERS["zigbee_a"].payload(zones["zigbee_a"])
    assert topic == "zigbee2mqtt/group_a/set"
    assert payload["state"] == "ON"
    assert payload["color"] == {"hue": 120, "saturation": 40}
    assert ADAPTERS["strip_a"].topic == "shm/strip/strip_a/set"
    assert ADAPTERS["strip_b"].topic == "test/strip/bravo/set"


def test_cloud_scene_uses_one_command_for_both_strips() -> None:
    cloud = initial_zones()["strip_b"]
    apply_patch(cloud, {"power": True, "hue": 350, "brightness": 80, "effect": "pulse"})
    payload = ADAPTERS["strip_b"].payload(cloud)
    assert cloud.devices == ["strip_b_1", "strip_b_2"]
    assert payload["effect"] == "pulse"
    assert payload["hue"] == 350
    assert payload["brightness"] == 80


def test_strip_command_rejects_invalid_data() -> None:
    payload = StripCommand().json()
    payload["brightness"] = 101
    try:
        StripCommand.parse(payload)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid command was accepted")


def test_fractional_values_survive_api_state_and_pi_command() -> None:
    state = initial_zones()["strip_a"]
    apply_patch(state, {"hue": 181.125, "saturation": 50.25, "brightness": 42.75, "velocity": 63.5})
    payload = ADAPTERS["strip_a"].payload(state)
    command = StripCommand.parse(payload)
    assert (command.hue, command.saturation, command.brightness, command.velocity) == (181.125, 50.25, 42.75, 63.5)
    assert state.json()["brightness"] == 42.75
    assert render(StripCommand(power=True, brightness=42.75), 0, LEDS) != render(StripCommand(power=True, brightness=43.75), 0, LEDS)


def test_zigbee_report_keeps_native_precision_but_output_quantizes_brightness() -> None:
    state = initial_zones()["zigbee_a"]
    apply_report(state, {"state": "ON", "brightness": 127, "color": {"hue": 181.125, "saturation": 50.25}})
    assert state.brightness == pytest.approx(50.0)
    assert state.hue == 181.125
    assert state.saturation == 50.25
    state.brightness = 42.75
    output = ADAPTERS["zigbee_a"].payload(state)
    assert output["brightness"] == round(42.75 * 254 / 100)
    assert output["color"] == {"hue": 181.125, "saturation": 50.25}


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), float("-inf"), 100.01])
def test_strip_command_rejects_invalid_fractional_values(bad: object) -> None:
    payload = StripCommand().json()
    payload["brightness"] = bad
    with pytest.raises(ValueError):
        StripCommand.parse(payload)


def test_old_retained_strip_command_is_rejected() -> None:
    payload = StripCommand().json()
    payload["speed"] = payload.pop("velocity")
    with pytest.raises(ValueError, match="velocity"):
        StripCommand.parse(payload)


def test_scenes_start_with_every_lamp_lit() -> None:
    for state in initial_zones().values():
        assert state.active == state.devices


def test_zigbee_scene_with_every_lamp_uses_one_group_message() -> None:
    state = initial_zones()["zigbee_a"]
    apply_patch(state, {"power": True})
    assert ADAPTERS["zigbee_a"].messages(state) == [("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(state))]


def test_zigbee_mask_sends_lamp_by_lamp_without_group_on() -> None:
    state = initial_zones()["zigbee_b"]
    apply_patch(state, {"power": True, "hue": 200, "active": ["zigbee_b_1", "zigbee_b_3"]})
    lit = ADAPTERS["zigbee_b"].payload(state)
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", lit),
        ("zigbee2mqtt/zigbee_b_2/set", {"state": "OFF"}),
        ("zigbee2mqtt/zigbee_b_3/set", lit),
    ]


def test_scene_off_turns_the_whole_group_off_whatever_the_mask() -> None:
    state = initial_zones()["zigbee_c"]
    apply_patch(state, {"power": False, "active": ["zigbee_c_2"]})
    assert ADAPTERS["zigbee_c"].messages(state) == [("zigbee2mqtt/zigbee_c/set", {"state": "OFF"})]


def test_mask_is_normalized_to_device_order_and_validated() -> None:
    zones = initial_zones()
    assert normalize_active(zones["zigbee_a"], ["zigbee_a_4", "zigbee_a_1"]) == ["zigbee_a_1", "zigbee_a_4"]
    assert normalize_active(zones["zigbee_b"], []) == []
    for zone_id, active, message in [
        ("zigbee_b", ["zigbee_b_9"], "Unknown lamp"),
        ("zigbee_b", ["zigbee_b_1", "zigbee_b_1"], "Duplicate"),
        ("strip_b", ["strip_b_1"], "only selectable for Zigbee"),
    ]:
        with pytest.raises(ValueError, match=message):
            normalize_active(zones[zone_id], active)


def test_strip_scenes_keep_one_message() -> None:
    state = initial_zones()["strip_b"]
    apply_patch(state, {"power": True})
    assert ADAPTERS["strip_b"].messages(state) == [("test/strip/bravo/set", ADAPTERS["strip_b"].payload(state))]
