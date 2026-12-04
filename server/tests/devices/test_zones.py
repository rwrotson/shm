import pytest

from shm.devices.adapters import (
    COOLEST_MIRED,
    WARMEST_MIRED,
    Sent,
    ZigbeeGroupAdapter,
    color_temp,
    level_command,
    zigbee_broadcasts,
    zigbee_changes,
)
from shm.devices.raw_levels import RawLevels
from shm.devices.zones import (
    ZoneState,
    apply_report,
    effective,
    normalize_active,
    normalize_disabled,
    normalize_lamps,
    set_disabled,
)
from shm.devices.zones import initial_zones as zones_of
from tests.support.parts import apply_part1
from tests.support.setup import ADAPTERS, SETUP


def initial_zones() -> dict[str, ZoneState]:
    return zones_of(SETUP)


def test_zone_adapters_keep_device_protocols_separate() -> None:
    zones = initial_zones()
    apply_part1(zones["zigbee_a"], {"power": True, "hue": 120, "saturation": 40, "brightness": 50})
    topic = ADAPTERS["zigbee_a"].topic
    payload = ADAPTERS["zigbee_a"].payload(zones["zigbee_a"])
    assert topic == "zigbee2mqtt/group_a/set"
    assert payload["state"] == "ON"
    assert payload["color"] == {"hue": 120, "saturation": 40}
    assert ADAPTERS["strip_a"].topic == "shm/strip/strip_a/set"
    assert ADAPTERS["strip_b"].topic == "test/strip/bravo/set"


def test_cloud_scene_uses_one_command_for_both_strips() -> None:
    cloud = initial_zones()["strip_b"]
    apply_part1(cloud, {"power": True, "hue": 350, "brightness": 80, "effect": "pulse"})
    payload = ADAPTERS["strip_b"].payload(cloud)
    assert cloud.devices == ["strip_b_1", "strip_b_2"]
    assert payload["power"] is True
    assert list(payload["strips"]) == cloud.devices
    for values in payload["strips"].values():
        assert (values["effect"], values["hue"], values["brightness"]) == ("pulse", 350, 80)


def test_zigbee_report_keeps_native_precision_but_output_quantizes_brightness() -> None:
    state = initial_zones()["zigbee_a"]
    apply_report(
        state,
        {"state": "ON", "brightness": 127, "color": {"hue": 181.125, "saturation": 50.25}},
    )
    assert state.parts[0].brightness == pytest.approx(50.0)
    assert state.parts[0].hue == 181.125
    assert state.parts[0].saturation == 50.25
    state.parts[0].brightness = 42.75
    output = ADAPTERS["zigbee_a"].payload(state)
    assert output["brightness"] == round(42.75 * 254 / 100)
    assert output["color"] == {"hue": 181.125, "saturation": 50.25}


def test_scenes_start_with_every_lamp_lit() -> None:
    for state in initial_zones().values():
        assert state.active == state.devices


def test_zigbee_scene_with_every_lamp_uses_one_group_message() -> None:
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True})
    assert ADAPTERS["zigbee_a"].messages(state) == [
        ("zigbee2mqtt/group_a/set", ADAPTERS["zigbee_a"].payload(state)),
    ]


def test_zigbee_mask_sends_lamp_by_lamp_without_group_on() -> None:
    state = initial_zones()["zigbee_b"]
    apply_part1(state, {"power": True, "hue": 200, "active": ["zigbee_b_1", "zigbee_b_3"]})
    lit = ADAPTERS["zigbee_b"].payload(state)
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", lit),
        ("zigbee2mqtt/zigbee_b_2/set", {"state": "OFF"}),
        ("zigbee2mqtt/zigbee_b_3/set", lit),
    ]


def test_scene_off_turns_the_whole_group_off_whatever_the_mask() -> None:
    state = initial_zones()["zigbee_c"]
    apply_part1(state, {"power": False, "active": ["zigbee_c_2"]})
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
    apply_part1(state, {"power": True})
    assert ADAPTERS["strip_b"].messages(state) == [
        ("test/strip/bravo/set", ADAPTERS["strip_b"].payload(state)),
    ]


def test_disabled_lamps_get_no_commands_and_no_group_on() -> None:
    state = initial_zones()["zigbee_b"]
    set_disabled(state, normalize_disabled(state, ["zigbee_b_2"]))
    assert state.active == ["zigbee_b_1", "zigbee_b_3"]
    apply_part1(state, {"power": True})
    lit = ADAPTERS["zigbee_b"].payload(state)
    assert ADAPTERS["zigbee_b"].messages(state) == [
        ("zigbee2mqtt/zigbee_b_1/set", lit),
        ("zigbee2mqtt/zigbee_b_3/set", lit),
    ]
    apply_part1(state, {"power": False})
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
    apply_part1(state, {"hue": 10})
    assert state.preset is None


def test_zigbee_white_at_zero_saturation_uses_colour_temperature() -> None:
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True, "hue": 0, "saturation": 0, "brightness": 50})
    payload = ADAPTERS["zigbee_a"].payload(state)
    assert "color" not in payload
    assert payload["color_temp"] == COOLEST_MIRED
    apply_part1(state, {"hue": 127 * 360 / 128})
    assert ADAPTERS["zigbee_a"].payload(state)["color_temp"] == WARMEST_MIRED
    assert color_temp(-5) == COOLEST_MIRED
    assert color_temp(400) == WARMEST_MIRED
    apply_part1(state, {"saturation": 1})
    assert "color_temp" not in ADAPTERS["zigbee_a"].payload(state)


def test_zigbee_changes_send_only_what_differs() -> None:
    on = {"state": "ON", "brightness": 100, "color": {"hue": 10, "saturation": 50}, "transition": 0}
    off = {"state": "OFF"}
    assert zigbee_changes(None, on) == [on]
    assert zigbee_changes(off, on) == [on]
    assert zigbee_changes(on, on) == []
    assert zigbee_changes(on, {**on, "brightness": 120}) == [level_command(120)]
    hue = {**on, "color": {"hue": 20, "saturation": 50}}
    assert zigbee_changes(on, hue) == [{"color": hue["color"], "transition": 0}]
    both = {**hue, "brightness": 7}
    assert zigbee_changes(on, both) == [
        {"color": hue["color"], "transition": 0},
        level_command(7),
    ]
    white = {"state": "ON", "brightness": 100, "color_temp": 300, "transition": 0}
    assert zigbee_changes(on, white) == [{"color_temp": 300, "transition": 0}]
    assert zigbee_changes(on, off) == [off]
    assert zigbee_changes(None, off) == [off]
    assert zigbee_changes(off, off) == []


def test_level_command_is_a_raw_zcl_move_with_a_short_transition() -> None:
    command = level_command(200)["command"]
    assert command["cluster"] == "genLevelCtrl"
    assert command["command"] == "moveToLevelWithOnOff"
    assert command["payload"]["level"] == 200
    assert command["payload"]["transtime"] == 1


def test_zigbee_commands_follow_group_and_mask_state() -> None:
    adapter = ADAPTERS["zigbee_b"]
    state = initial_zones()["zigbee_b"]
    sent: Sent = {}
    apply_part1(state, {"power": True})
    full = adapter.payload(state)
    assert adapter.commands(state, sent) == [("zigbee2mqtt/zigbee_b/set", full)]
    assert adapter.commands(state, sent) == []
    apply_part1(state, {"brightness": 20})
    assert adapter.commands(state, sent) == [("zigbee2mqtt/zigbee_b/set", level_command(51))]
    # Masking one lamp sends only its OFF: the others are already lit by the group.
    apply_part1(state, {"active": ["zigbee_b_1", "zigbee_b_3"]})
    assert adapter.commands(state, sent) == [("zigbee2mqtt/zigbee_b_2/set", {"state": "OFF"})]
    assert "zigbee2mqtt/zigbee_b/set" not in sent
    # A parameter change reaches only the lit lamps; the dark one is not told OFF again.
    apply_part1(state, {"hue": 90})
    colour = {"color": {"hue": 90, "saturation": 100}, "transition": 0}
    assert adapter.commands(state, sent) == [
        ("zigbee2mqtt/zigbee_b_1/set", colour),
        ("zigbee2mqtt/zigbee_b_3/set", colour),
    ]
    # Lighting every lamp again goes back to one complete group command.
    apply_part1(state, {"active": state.devices})
    assert adapter.commands(state, sent) == [
        ("zigbee2mqtt/zigbee_b/set", adapter.payload(state)),
    ]
    apply_part1(state, {"power": False})
    assert adapter.commands(state, sent) == [("zigbee2mqtt/zigbee_b/set", {"state": "OFF"})]
    # A parameter change while off sends nothing.
    apply_part1(state, {"brightness": 90})
    assert adapter.commands(state, sent) == []


def test_zigbee_brightness_zero_turns_the_lamps_off_but_keeps_power() -> None:
    adapter = ADAPTERS["zigbee_b"]
    state = initial_zones()["zigbee_b"]
    sent: Sent = {}
    apply_part1(state, {"power": True, "brightness": 20})
    adapter.commands(state, sent)
    apply_part1(state, {"brightness": 0})
    assert adapter.commands(state, sent) == [("zigbee2mqtt/zigbee_b/set", {"state": "OFF"})]
    assert state.power is True
    # Leaving 0 lights the lamps again with the complete payload.
    apply_part1(state, {"brightness": 20})
    assert adapter.commands(state, sent) == [("zigbee2mqtt/zigbee_b/set", adapter.payload(state))]
    assert adapter.payload(state)["brightness"] == 51
    # Under MASK the scene goes dark like an OFF scene: one group OFF.
    apply_part1(state, {"active": ["zigbee_b_1"], "brightness": 0})
    assert adapter.messages(state) == [("zigbee2mqtt/zigbee_b/set", {"state": "OFF"})]


def test_zigbee_off_report_at_brightness_zero_keeps_power_and_level() -> None:
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True, "brightness": 0})
    assert apply_report(state, {"state": "OFF", "brightness": 51}) is False
    assert (state.power, state.parts[0].brightness) == (True, 0)
    # Above 0 an OFF report means the lamps were switched off elsewhere.
    apply_part1(state, {"brightness": 20})
    assert apply_report(state, {"state": "OFF"}) is True
    assert state.power is False


def test_zigbee_settle_resends_the_last_raw_brightness_through_zigbee2mqtt() -> None:
    adapter = ZigbeeGroupAdapter("group_a")
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True, "brightness": 12})
    topic = "zigbee2mqtt/group_a/set"
    pending = RawLevels()
    pending.track([(topic, level_command(10)), (topic, level_command(30))])
    pending.track([(topic, {"color_temp": 300, "transition": 0})])
    assert pending.corrections({topic: 30}) == [(topic, {"brightness": 30, "transition": 0})]
    assert adapter.settle(state, pending) == [(topic, {"brightness": 30, "transition": 0})]
    apply_part1(state, {"brightness": 20})
    assert adapter.settle(state, pending) == []
    pending.track(adapter.messages(state))
    assert not pending


def test_strip_commands_skip_unchanged_states() -> None:
    adapter = ADAPTERS["strip_b"]
    state = initial_zones()["strip_b"]
    sent: Sent = {}
    assert adapter.commands(state, sent) == [(adapter.topic, adapter.payload(state))]
    assert adapter.commands(state, sent) == []
    apply_part1(state, {"hue": 5})
    assert adapter.commands(state, sent) == [(adapter.topic, adapter.payload(state))]


def test_held_report_keeps_values_but_marks_health() -> None:
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True, "brightness": 80})
    apply_report(state, {"state": "OFF", "brightness": 10}, values=False)
    assert state.power is True
    assert state.parts[0].brightness == 80
    assert state.online is True
    assert state.pending is False


def test_zigbee_broadcast_costs_count_the_tuya_read() -> None:
    adapter = ADAPTERS["zigbee_a"]
    full = {"state": "ON", "brightness": 1, "color_temp": 300, "transition": 0}
    assert zigbee_broadcasts(full) == 3
    assert zigbee_broadcasts({"brightness": 5, "transition": 0}) == 2
    assert zigbee_broadcasts({"color": {"hue": 1, "saturation": 1}, "transition": 0}) == 1
    assert zigbee_broadcasts(level_command(5)) == 1
    assert zigbee_broadcasts({"state": "OFF"}) == 1
    # Lamp commands are unicast.
    assert adapter.broadcasts([(adapter.topic, full), ("zigbee2mqtt/zigbee_a_1/set", full)]) == 3
    assert ADAPTERS["strip_a"].broadcasts([(ADAPTERS["strip_a"].topic, {})]) == 0


def test_zigbee_report_of_the_same_level_keeps_the_precise_brightness() -> None:
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True, "brightness": 80})
    assert apply_report(state, {"brightness": 203}) is False
    assert state.parts[0].brightness == 80
    assert apply_report(state, {"brightness": 127}) is True
    assert state.parts[0].brightness == 50
    assert state.power is True


@pytest.mark.parametrize(("level", "expected"), [(0, 0), (254, 100)])
def test_zigbee_partial_brightness_accepts_both_endpoints(level: int, expected: int) -> None:
    state = initial_zones()["zigbee_a"]
    assert apply_report(state, {"brightness": level, "power": "OFF", "hue": -1}) is True
    assert state.parts[0].brightness == expected
    assert state.power is False
    assert state.parts[0].hue == 30


def test_strip_report_uses_percent_and_ignores_zigbee_fields() -> None:
    state = initial_zones()["strip_a"]
    state.parts[0].effect = "pulse"
    assert (
        apply_report(
            state,
            {
                "power": True,
                "strips": {
                    "strip_a_1": {
                        "brightness": 42.375,
                        "effect": None,
                        "velocity": 50.125,
                        "color": {"hue": 210},
                    },
                    "unknown_strip": {"brightness": 1},
                },
                "state": "OFF",
            },
        )
        is True
    )
    assert state.power is True
    assert state.parts[0].brightness == 42.375
    assert state.parts[0].effect is None
    assert state.parts[0].velocity == 50.125
    assert state.parts[0].hue == 30


@pytest.mark.parametrize("values", [True, False], ids=["fresh", "held"])
@pytest.mark.parametrize(
    ("zone_id", "report"),
    [
        ("zigbee_a", {"state": "TOGGLE"}),
        ("zigbee_a", {"state": "ON", "brightness": 255}),
        ("zigbee_a", {"state": "ON", "color": []}),
        ("zigbee_a", {"state": "ON", "color": {"hue": 40.5, "saturation": "25"}}),
        ("strip_a", {"power": "false", "strips": {"strip_a_1": {"brightness": 50}}}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": {"brightness": 101}}}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": {"brightness": True}}}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": {"hue": float("nan")}}}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": {"velocity": float("inf")}}}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": {"saturation": None}}}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": {"effect": {"name": "pulse"}}}}),
        ("strip_a", {"power": True, "strips": {"other": {"brightness": -1}}}),
        ("strip_a", {"power": True, "strips": []}),
        ("strip_a", {"power": True, "strips": {"strip_a_1": 5}}),
        ("strip_a", {"power": True, "online": 0}),
        ("strip_a", {"power": True, "error": ["fault"]}),
        ("strip_a", {"online": False, "strips": {"strip_a_1": {"hue": -1}}}),
        ("strip_a", {"error": "fault", "strips": {"strip_a_1": {"velocity": 101}}}),
    ],
)
def test_malformed_report_leaves_values_and_health_unchanged(
    zone_id: str,
    report: dict[str, object],
    values: bool,
) -> None:
    state = initial_zones()[zone_id]
    state.online = True
    state.pending = True
    state.errors.status = "previous error"
    before = state.json()

    assert apply_report(state, report, values=values) is None
    assert state.json() == before


def test_zigbee_xy_report_updates_health_without_changing_color() -> None:
    state = initial_zones()["zigbee_a"]
    state.pending = True
    state.errors.status = "previous error"

    assert apply_report(state, {"color": {"x": 0.3, "y": 0.4}, "linkquality": 100}) is False
    assert (state.parts[0].hue, state.parts[0].saturation) == (30, 100)
    assert state.online
    assert not state.pending
    assert state.json()["error"] is None


def test_lamp_overrides_are_validated_ordered_and_follow_the_scene() -> None:
    zones = initial_zones()
    state = zones["zigbee_a"]
    lamps = {"zigbee_a_3": {"hue": 10.0}, "zigbee_a_1": {}, "zigbee_a_2": {"brightness": 5.0}}
    assert list(normalize_lamps(state, lamps)) == ["zigbee_a_2", "zigbee_a_3"]
    with pytest.raises(ValueError, match="Unknown lamp: nope"):
        normalize_lamps(state, {"nope": {"hue": 1.0}})
    with pytest.raises(ValueError, match="only available for Zigbee"):
        normalize_lamps(zones["strip_a"], {})
    apply_part1(state, {"hue": 200.0, "lamps": {"zigbee_a_2": {"brightness": 5.0}}})
    assert effective(state, "zigbee_a_2") == (200.0, 100.0, 5.0)
    assert effective(state, "zigbee_a_1") == effective(state) == (200.0, 100.0, 60.0)


def test_lamp_overrides_send_each_lamp_its_own_parameters() -> None:
    adapter = ADAPTERS["zigbee_a"]
    assert isinstance(adapter, ZigbeeGroupAdapter)
    state = initial_zones()["zigbee_a"]
    lamps = {
        "zigbee_a_1": {"hue": 120.0, "saturation": 0.0, "brightness": 40.0},
        "zigbee_a_2": {"brightness": 0.0},
    }
    apply_part1(state, {"lamps": lamps})
    # Off: the group turns everything off, overrides or not.
    assert not adapter.per_lamp(state)
    assert adapter.messages(state) == [(adapter.topic, {"state": "OFF"})]
    apply_part1(state, {"power": True, "brightness": 0.0})
    assert adapter.per_lamp(state)
    by_topic = dict(adapter.messages(state))
    # A lamp with its own brightness lights up while the scene is dark, a dark lamp is OFF.
    assert by_topic["zigbee2mqtt/zigbee_a_1/set"]["color_temp"] == color_temp(120.0)
    assert by_topic["zigbee2mqtt/zigbee_a_2/set"] == {"state": "OFF"}
    assert by_topic["zigbee2mqtt/zigbee_a_3/set"] == {"state": "OFF"}
    apply_part1(state, {"brightness": 50.0})
    assert by_topic != dict(adapter.messages(state))
    assert dict(adapter.messages(state))["zigbee2mqtt/zigbee_a_3/set"]["brightness"] == 127
    # Overrides of masked lamps do not split the group.
    apply_part1(state, {"lamps": {}, "active": state.devices})
    assert not adapter.per_lamp(state)


def test_settle_corrects_each_lamp_to_its_own_level() -> None:
    adapter = ADAPTERS["zigbee_a"]
    assert isinstance(adapter, ZigbeeGroupAdapter)
    state = initial_zones()["zigbee_a"]
    apply_part1(state, {"power": True, "brightness": 50.0})
    apply_part1(state, {"lamps": {"zigbee_a_1": {"brightness": 20.0}}})
    lamp_1, lamp_2 = "zigbee2mqtt/zigbee_a_1/set", "zigbee2mqtt/zigbee_a_2/set"
    pending = RawLevels()
    pending.track([(lamp_1, level_command(51)), (lamp_2, level_command(127))])
    assert adapter.settle(state, pending) == [
        (lamp_1, {"brightness": 51, "transition": 0}),
        (lamp_2, {"brightness": 127, "transition": 0}),
    ]
