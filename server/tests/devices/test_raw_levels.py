from typing import Any

from shm.devices.adapters import level_command
from shm.devices.raw_levels import RawLevels

GROUP = "zigbee2mqtt/group/set"
LAMP_A = "zigbee2mqtt/lamp_a/set"
LAMP_B = "zigbee2mqtt/lamp_b/set"
PART = "zigbee2mqtt/group_part1/set"
GROUPS = {GROUP: [LAMP_A, LAMP_B]}


def correction(level: int) -> dict[str, Any]:
    return {"brightness": level, "transition": 0}


def test_track_keeps_the_last_raw_level() -> None:
    levels = RawLevels()
    levels.track([(GROUP, level_command(10)), (GROUP, level_command(30))])
    levels.track([(GROUP, {"color_temp": 300, "transition": 0})])
    assert levels.corrections({GROUP: 30}) == [(GROUP, correction(30))]


def test_brightness_or_off_clears_the_level() -> None:
    levels = RawLevels()
    levels.track([(GROUP, level_command(10)), (LAMP_A, level_command(10))])
    levels.track([(GROUP, {"state": "ON", "brightness": 10})])
    levels.track([(LAMP_A, {"state": "OFF"})])
    assert not levels


def test_retarget_moves_the_group_level_to_lit_lamps() -> None:
    levels = RawLevels()
    levels.track([(GROUP, level_command(10)), (LAMP_B, level_command(5))])
    levels.retarget(GROUPS, [LAMP_A])
    assert levels.corrections({LAMP_A: 10, LAMP_B: 5}) == [(LAMP_A, correction(10))]


def test_retarget_keeps_levels_while_the_group_stays_lit() -> None:
    levels = RawLevels()
    levels.track([(GROUP, level_command(10))])
    levels.retarget(GROUPS, [GROUP])
    assert levels.corrections({GROUP: 10}) == [(GROUP, correction(10))]


def test_retarget_does_not_overwrite_a_lamp_level() -> None:
    levels = RawLevels()
    levels.track([(GROUP, level_command(10)), (LAMP_A, level_command(7))])
    levels.retarget(GROUPS, [LAMP_A])
    assert levels.corrections({LAMP_A: 7}) == [(LAMP_A, correction(7))]
    assert levels.corrections({LAMP_A: 10}) == []


def test_corrections_only_include_matching_levels_and_clear_empties() -> None:
    levels = RawLevels()
    levels.track([(LAMP_A, level_command(10)), (LAMP_B, level_command(20))])
    assert levels.corrections({LAMP_A: 99, LAMP_B: 20}) == [(LAMP_B, correction(20))]
    assert levels.corrections({}) == []
    levels.clear()
    assert not levels


def test_retarget_moves_a_part_group_level_only_to_its_own_lit_lamps() -> None:
    levels = RawLevels()
    levels.track([(PART, level_command(12))])
    levels.retarget({GROUP: [LAMP_A, LAMP_B], PART: [LAMP_A]}, [LAMP_A, LAMP_B])
    assert levels.corrections({LAMP_A: 12, LAMP_B: 12}) == [(LAMP_A, correction(12))]
