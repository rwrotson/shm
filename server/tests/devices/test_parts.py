"""Subscenes (parts): state, PATCH merging, reports and the per-part sending decision."""

from typing import Any

import pytest

from shm.core.config import Setup
from shm.devices.adapters import (
    Sent,
    StripAdapter,
    ZigbeeGroupAdapter,
    adapter_for,
    build_adapters,
    level_command,
)
from shm.devices.raw_levels import RawLevels
from shm.devices.zones import (
    Part,
    ZoneState,
    apply_patch,
    apply_report,
    carry_over,
    effective,
    initial_zones,
    normalize_parts,
    set_disabled,
)
from shm.services.pacing import RESERVE
from shm.services.setup_editor import edit_scene
from tests.support.setup import SETUP

LAMPS = list(SETUP.scene("zigbee_a").devices)
SPLIT = edit_scene(
    edit_scene(SETUP, "zigbee_a", {"subscenes": [LAMPS[:2], LAMPS[2:]]}),
    "strip_b",
    {"subscenes": [["strip_b_1"], ["strip_b_2"]]},
)
GROUP = "zigbee2mqtt/group_a/set"
PART_1 = "zigbee2mqtt/group_a_part1/set"
PART_2 = "zigbee2mqtt/group_a_part2/set"


def lamp(device: str) -> str:
    return f"zigbee2mqtt/{device}/set"


def split_zone(setup: Setup = SPLIT) -> tuple[ZoneState, ZigbeeGroupAdapter]:
    adapter = build_adapters(setup)["zigbee_a"]
    assert isinstance(adapter, ZigbeeGroupAdapter)
    return initial_zones(setup)["zigbee_a"], adapter


def two_colours(state: ZoneState) -> None:
    apply_patch(
        state,
        {"power": True, "parts": {0: {"hue": 10.0}, 1: {"hue": 200.0, "brightness": 30.0}}},
    )


def test_state_has_one_part_per_subscene_and_serves_parts() -> None:
    zones = initial_zones(SPLIT)
    assert len(zones["zigbee_a"].parts) == 2
    assert zones["zigbee_a"].part_devices == [LAMPS[:2], LAMPS[2:]]
    public = zones["zigbee_a"].json()
    assert public["parts"] == [{"hue": 30.0, "saturation": 100.0, "brightness": 60.0}] * 2
    assert "part_devices" not in public
    assert "hue" not in public
    assert "brightness" not in public
    strip = zones["strip_b"].json()["parts"]
    assert strip[1] == {
        "hue": 30.0,
        "saturation": 100.0,
        "brightness": 60.0,
        "effect": None,
        "velocity": 50.0,
    }
    assert len(initial_zones(SETUP)["zigbee_a"].parts) == 1


def test_patch_merges_parts_field_by_field() -> None:
    state, _ = split_zone()
    apply_patch(state, {"parts": {1: {"hue": 5.0}}})
    apply_patch(state, {"parts": {1: {"brightness": 7.0}}})
    assert state.parts[0] == Part()
    assert state.parts[1] == Part(hue=5.0, brightness=7.0)
    assert state.power is False
    strip = initial_zones(SPLIT)["strip_b"]
    apply_patch(strip, {"parts": {1: {"effect": "pulse"}}})
    apply_patch(strip, {"parts": {1: {"effect": None}, 0: {"velocity": 3.0}}})
    assert (strip.parts[1].effect, strip.parts[0].velocity) == (None, 3.0)


def test_normalize_parts_checks_numbers_and_effects() -> None:
    state, _ = split_zone()
    assert normalize_parts(state, {"2": {"hue": 1.0}, "1": {}}) == {1: {"hue": 1.0}, 0: {}}
    for number in ("0", "3", "x", "01x", "²"):
        with pytest.raises(ValueError, match=f"Unknown part: {number}"):
            normalize_parts(state, {number: {}})
    with pytest.raises(ValueError, match="only available for strip"):
        normalize_parts(state, {"1": {"velocity": 1.0}})
    strip = initial_zones(SPLIT)["strip_b"]
    assert normalize_parts(strip, {"2": {"effect": None}}) == {1: {"effect": None}}


def test_effective_values_are_the_lamps_part_plus_its_own() -> None:
    state, _ = split_zone()
    two_colours(state)
    apply_patch(state, {"lamps": {LAMPS[3]: {"saturation": 5.0}}})
    assert effective(state, LAMPS[0]) == (10.0, 100.0, 60.0)
    assert effective(state, LAMPS[3]) == (200.0, 5.0, 30.0)
    assert effective(state, part=1) == (200.0, 100.0, 30.0)
    assert state.part_of("unknown") == 0


def test_carry_over_maps_parts_by_index_and_new_parts_take_part_one() -> None:
    previous, _ = split_zone()
    two_colours(previous)
    three = edit_scene(SPLIT, "zigbee_a", {"subscenes": [LAMPS[:1], LAMPS[1:2], LAMPS[2:]]})
    state = initial_zones(three)["zigbee_a"]
    carry_over(state, previous)
    assert [part.hue for part in state.parts] == [10.0, 200.0, 10.0]
    state.parts[2].hue = 1.0
    assert previous.parts[0].hue == 10.0
    single = initial_zones(SETUP)["zigbee_a"]
    carry_over(single, previous)
    assert (single.power, [part.hue for part in single.parts]) == (True, [10.0])


def test_one_part_scene_is_unchanged_by_the_part_groups() -> None:
    adapter = build_adapters(SETUP)["zigbee_a"]
    assert isinstance(adapter, ZigbeeGroupAdapter)
    assert adapter.parts == ()
    assert adapter.part_state_topics == ()
    state = initial_zones(SETUP)["zigbee_a"]
    apply_patch(state, {"power": True})
    assert adapter.messages(state) == [(GROUP, adapter.payload(state))]


def test_split_scene_sends_each_part_through_its_group_and_off_through_the_scene() -> None:
    state, adapter = split_zone()
    assert adapter.part_state_topics == (
        "zigbee2mqtt/group_a_part1",
        "zigbee2mqtt/group_a_part2",
    )
    sent: Sent = {}
    two_colours(state)
    on = adapter.commands(state, sent)
    # ON per part: a raw level command (switches on, no Tuya read) and the colour, 2 broadcasts.
    assert on == [
        (PART_1, level_command(round(60 * 254 / 100))),
        (PART_1, {"color": {"hue": 10.0, "saturation": 100.0}, "transition": 0.0}),
        (PART_2, level_command(round(30 * 254 / 100))),
        (PART_2, {"color": {"hue": 200.0, "saturation": 100.0}, "transition": 0.0}),
    ]
    assert adapter.broadcasts(on) == 4
    assert sent[PART_1]["state"] == "ON"
    apply_patch(state, {"parts": {1: {"brightness": 40.0}}})
    drag = adapter.commands(state, sent, 0.4)
    assert drag == [(PART_2, level_command(round(40 * 254 / 100), 0.4))]
    assert adapter.broadcasts(drag) == 1
    apply_patch(state, {"power": False})
    off = adapter.commands(state, sent)
    assert off == [(GROUP, {"state": "OFF"})]
    assert adapter.broadcasts(off) == 1
    assert adapter.commands(state, sent) == []
    apply_patch(state, {"power": True})
    assert [topic for topic, _ in adapter.commands(state, sent)] == [PART_1, PART_1, PART_2, PART_2]
    apply_patch(state, {"power": False})
    assert adapter.commands(state, sent) == [(GROUP, {"state": "OFF"})]


@pytest.mark.parametrize(
    "change",
    [
        {"active": LAMPS[:1] + LAMPS[2:]},
        {"lamps": {LAMPS[1]: {"hue": 99.0}}},
        {"disabled": [LAMPS[1]]},
    ],
    ids=["mask", "own", "disabled"],
)
def test_a_part_goes_lamp_by_lamp_alone(change: dict[str, Any]) -> None:
    state, adapter = split_zone()
    two_colours(state)
    if "disabled" in change:
        set_disabled(state, change["disabled"])
    else:
        apply_patch(state, change)
    topics = [topic for topic, _ in adapter.messages(state)]
    expected = [lamp(LAMPS[0])] if "disabled" in change else [lamp(LAMPS[0]), lamp(LAMPS[1])]
    assert topics == [*expected, PART_2]
    assert adapter.per_lamp(state)
    assert adapter.per_lamp(state, 0)
    assert not adapter.per_lamp(state, 1)
    assert adapter.overridden(state, 0) == ("lamps" in change)
    assert not adapter.overridden(state, 1)
    payloads = dict(adapter.messages(state))
    if "active" in change:
        assert payloads[lamp(LAMPS[1])] == {"state": "OFF"}
    if "lamps" in change:
        assert payloads[lamp(LAMPS[1])]["color"]["hue"] == 99.0


def test_a_dark_part_with_a_masked_lamp_keeps_its_group() -> None:
    state, adapter = split_zone()
    apply_patch(state, {"power": True, "active": LAMPS[1:], "parts": {0: {"brightness": 0.0}}})
    assert adapter.messages(state)[0] == (PART_1, {"state": "OFF"})


def test_off_scene_with_a_disabled_lamp_goes_lamp_by_lamp() -> None:
    state, adapter = split_zone()
    set_disabled(state, [LAMPS[4]])
    assert adapter.messages(state) == [(lamp(device), {"state": "OFF"}) for device in LAMPS[:4]]


def test_switching_a_part_to_its_lamps_and_back_keeps_dedup_right() -> None:
    state, adapter = split_zone()
    sent: Sent = {}
    two_colours(state)
    adapter.commands(state, sent)
    apply_patch(state, {"active": LAMPS[1:]})
    assert adapter.commands(state, sent) == [(lamp(LAMPS[0]), {"state": "OFF"})]
    assert PART_1 not in sent
    assert PART_2 in sent
    apply_patch(state, {"active": LAMPS})
    back = adapter.commands(state, sent)
    assert [topic for topic, _ in back] == [PART_1, PART_1]
    assert "command" in back[0][1]


def test_one_part_scene_still_switches_on_with_the_full_payload() -> None:
    adapter = build_adapters(SETUP)["zigbee_a"]
    state = initial_zones(SETUP)["zigbee_a"]
    apply_patch(state, {"power": True})
    on = adapter.commands(state, {})
    assert on == [(GROUP, adapter.payload(state))]
    assert adapter.broadcasts(on) == 3


def test_white_part_switches_on_with_its_colour_temperature() -> None:
    state, adapter = split_zone()
    apply_patch(state, {"power": True, "parts": {1: {"saturation": 0.0}}})
    on = dict(adapter.commands(state, {}))
    assert set(on[PART_2]) == {"color_temp", "transition"}


@pytest.mark.parametrize("parts", [2, 3])
def test_no_part_batch_exceeds_the_spare_broadcast_window(parts: int) -> None:
    subscenes = [[device] for device in LAMPS[: parts - 1]] + [LAMPS[parts - 1 :]]
    state, adapter = split_zone(edit_scene(SETUP, "zigbee_a", {"subscenes": subscenes}))
    spare = ZigbeeGroupAdapter.broadcast_limit - RESERVE
    sent: Sent = {}
    steps: list[dict[str, Any]] = [
        {"power": True},
        {"parts": {index: {"hue": 99.0, "brightness": 20.0} for index in range(parts)}},
        {"active": LAMPS[1:]},
        {"active": LAMPS},
        {"power": False},
        {"power": True, "parts": {index: {"saturation": 0.0} for index in range(parts)}},
    ]
    costs = []
    for step in steps:
        apply_patch(state, step)
        commands = adapter.commands(state, sent)
        costs.append(adapter.broadcasts(commands))
        levels = RawLevels()
        levels.track(commands)
        costs.append(adapter.broadcasts(adapter.settle(state, levels)))
    assert max(costs) == 2 * parts
    assert max(costs) <= spare


def test_settle_moves_a_part_level_only_to_its_lit_lamps() -> None:
    state, adapter = split_zone()
    two_colours(state)
    levels = RawLevels()
    level = round(30 * 254 / 100)
    levels.track([(PART_2, level_command(level))])
    assert adapter.settle(state, levels) == [(PART_2, {"brightness": level, "transition": 0})]
    apply_patch(state, {"active": [LAMPS[0], LAMPS[2], LAMPS[3]]})
    assert adapter.settle(state, levels) == [
        (lamp(LAMPS[2]), {"brightness": level, "transition": 0}),
        (lamp(LAMPS[3]), {"brightness": level, "transition": 0}),
    ]


def test_part_group_reports_set_only_their_part_values() -> None:
    state, _ = split_zone()
    two_colours(state)
    report = {"state": "OFF", "brightness": 254, "color": {"hue": 77.0, "saturation": 5.0}}
    # The OFF report of a part group keeps power and the remembered level.
    assert apply_report(state, report, part=1) is False
    assert apply_report(state, {**report, "state": "ON"}, part=1) is True
    assert state.power is True
    assert state.parts[1] == Part(hue=77.0, saturation=5.0, brightness=100.0)
    assert state.parts[0].hue == 10.0
    # The scene group of a split scene: power only.
    assert apply_report(state, {"state": "ON", "color": {"hue": 1.0}}) is False
    assert apply_report(state, {"state": "OFF", "brightness": 1}) is True
    assert state.power is False
    assert state.parts[0].brightness == 60.0


def test_scene_group_off_while_every_part_is_dark_keeps_power() -> None:
    state, _ = split_zone()
    apply_patch(state, {"power": True, "parts": {0: {"brightness": 0.0}, 1: {"brightness": 0.0}}})
    assert apply_report(state, {"state": "OFF"}) is False
    assert state.power is True
    apply_patch(state, {"parts": {1: {"brightness": 50.0}}})
    assert apply_report(state, {"state": "OFF"}) is True


def test_strip_parts_send_and_report_values_per_strip() -> None:
    adapter = adapter_for(SPLIT.scene("strip_b"))
    assert isinstance(adapter, StripAdapter)
    assert adapter.part_state_topics == ()
    state = initial_zones(SPLIT)["strip_b"]
    apply_patch(state, {"power": True, "parts": {1: {"effect": "chase", "brightness": 10.0}}})
    payload = adapter.payload(state)
    assert payload["power"] is True
    assert payload["strips"]["strip_b_1"] == {
        "hue": 30.0,
        "saturation": 100.0,
        "brightness": 60.0,
        "effect": None,
        "velocity": 50.0,
    }
    assert payload["strips"]["strip_b_2"]["effect"] == "chase"
    assert payload["strips"]["strip_b_2"]["brightness"] == 10.0
    report = {
        "power": True,
        "strips": {"strip_b_2": {"velocity": 90.0, "extra": 1}, "strip_b_1": {"hue": 3.0}},
        "unknown": True,
    }
    assert apply_report(state, report) is True
    assert (state.parts[0].hue, state.parts[1].velocity) == (3.0, 90.0)
    assert apply_report(state, report) is False
    assert apply_report(state, {"strips": {"strip_b_1": {"hue": 400}}}) is None
