import pytest

from app.devices.adapters import COOLEST_MIRED, WARMEST_MIRED, color_temp
from app.devices.zones import (
    ZoneState,
    apply_patch,
    apply_report,
    normalize_active,
    normalize_disabled,
    set_disabled,
)
from app.devices.zones import initial_zones as zones_of
from tests.support.setup import ADAPTERS, SETUP


def initial_zones() -> dict[str, ZoneState]:
    return zones_of(SETUP)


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


def test_zigbee_report_keeps_native_precision_but_output_quantizes_brightness() -> None:
    state = initial_zones()["zigbee_a"]
    apply_report(
        state,
        {"state": "ON", "brightness": 127, "color": {"hue": 181.125, "saturation": 50.25}},
    )
    assert state.brightness == pytest.approx(50.0)
    assert state.hue == 181.125
    assert state.saturation == 50.25
    state.brightness = 42.75
    output = ADAPTERS["zigbee_a"].payload(state)
    assert output["brightness"] == round(42.75 * 254 / 100)
    assert output["color"] == {"hue": 181.125, "saturation": 50.25}


def test_scenes_start_with_every_lamp_lit() -> None:
    for state in initial_zones().values():
        assert state.active == state.devices


def test_zigbee_scene_with_every_lamp_uses_one_group_message() -> None:
    state = initial_zones()["zigbee_a"]
    apply_patch(state, {"power": True})
    assert ADAPTERS["zigbee_a"].messages(state) == [
        ("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(state)),
    ]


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
    assert normalize_active(zones["zigbee_a"], ["zigbee_a_4", "zigbee_a_1"]) == [
        "zigbee_a_1",
        "zigbee_a_4",
    ]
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
    assert ADAPTERS["strip_b"].messages(state) == [
        ("test/strip/bravo/set", ADAPTERS["strip_b"].payload(state)),
    ]


def test_disabled_lamps_get_no_commands_and_no_group_on() -> None:
    state = initial_zones()["zigbee_b"]
    set_disabled(state, normalize_disabled(state, ["zigbee_b_2"]))
    assert state.active == ["zigbee_b_1", "zigbee_b_3"]
    apply_patch(state, {"power": True})
    lit = ADAPTERS["zigbee_b"].payload(state)
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", lit),
        ("zigbee2mqtt/zigbee_b_3/set", lit),
    ]
    apply_patch(state, {"power": False})
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", {"state": "OFF"}),
        ("zigbee2mqtt/zigbee_b_3/set", {"state": "OFF"}),
    ]
    with pytest.raises(ValueError, match="disabled"):
        normalize_active(state, ["zigbee_b_2"])


def test_disabled_devices_are_validated() -> None:
    zones = initial_zones()
    assert normalize_disabled(zones["zigbee_a"], ["zigbee_a_5", "zigbee_a_1"]) == [
        "zigbee_a_1",
        "zigbee_a_5",
    ]
    for zone_id, devices, message in [
        ("zigbee_a", ["zigbee_b_1"], "Unknown device"),
        ("zigbee_a", ["zigbee_a_1", "zigbee_a_1"], "Duplicate"),
        ("strip_a", ["strip_a_1"], "only be disabled in Zigbee"),
    ]:
        with pytest.raises(ValueError, match=message):
            normalize_disabled(zones[zone_id], devices)


def test_loading_marks_preset_until_the_next_change() -> None:
    state = initial_zones()["strip_a"]
    state.preset = 4
    apply_patch(state, {"hue": 10})
    assert state.preset is None


def test_zigbee_white_at_zero_saturation_uses_colour_temperature() -> None:
    state = initial_zones()["zigbee_a"]
    apply_patch(state, {"power": True, "hue": 0, "saturation": 0, "brightness": 50})
    payload = ADAPTERS["zigbee_a"].payload(state)
    assert "color" not in payload
    assert payload["color_temp"] == WARMEST_MIRED
    apply_patch(state, {"hue": 127 * 360 / 128})
    assert ADAPTERS["zigbee_a"].payload(state)["color_temp"] == COOLEST_MIRED
    assert color_temp(-5) == WARMEST_MIRED
    assert color_temp(400) == COOLEST_MIRED
    apply_patch(state, {"saturation": 1})
    assert "color_temp" not in ADAPTERS["zigbee_a"].payload(state)
