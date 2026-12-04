import json
import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from shm.core.config import (
    DEFAULT_PATH,
    ConfigError,
    Setup,
    load_setup,
    parse_setup,
    save_setup,
)
from shm.core.env import load_env_settings
from shm.devices.adapters import ZigbeeGroupAdapter, build_adapters
from tests.support.setup import FIXTURE

ROOT = Path(__file__).resolve().parents[3]


def fixture_data() -> dict[str, Any]:
    return tomllib.loads(FIXTURE.read_text())


def test_fixture_defaults_and_public_view() -> None:
    setup = load_setup(FIXTURE)
    assert [scene.id for scene in setup.scenes] == [
        "strip_a",
        "strip_b",
        "zigbee_a",
        "zigbee_b",
        "zigbee_c",
    ]
    assert setup.scene("strip_a").topic == "shm/strip/strip_a"
    assert setup.scene("zigbee_b").topic == "zigbee_b"
    assert setup.scene("strip_b").leds == 600
    public = setup.public()
    assert public["scenes"][0] == {
        "id": "strip_a",
        "name": "Strip Alpha",
        "kind": "strip",
        "devices": ["strip_a_1"],
        "subscenes": [["strip_a_1"]],
        "leds": 432,
        "strips": [{"id": "strip_a_1", "leds": 432}],
        "current_limit_ma": 8000,
    }
    assert public["scenes"][2] == {
        "id": "zigbee_a",
        "name": "Zigbee Alpha",
        "kind": "zigbee",
        "devices": [f"zigbee_a_{n}" for n in range(1, 6)],
        "subscenes": [[f"zigbee_a_{n}" for n in range(1, 6)]],
    }
    assert public["psu"] == {
        "rating_ma": 10000,
        "meter_max_ma": 12000,
        "scenes": ["strip_a", "strip_b"],
    }


def test_config_path_comes_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHM_CONFIG", str(FIXTURE))
    assert load_setup(load_env_settings().shm_config).scenes[0].id == "strip_a"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda data: data["scenes"].append(dict(data["scenes"][0])),
            "duplicate scene id 'strip_a'",
        ),
        (lambda data: data["scenes"][0].update(kind="dmx"), "kind must be one of strip, zigbee"),
        (lambda data: data["scenes"][0].update(id="Strip A"), "lowercase letters"),
        (lambda data: data["scenes"][2].update(lamps=[""]), "lamps must be a list of names"),
        (lambda data: data["scenes"][2].update(lamps="zigbee_a_1"), "lamps must be a list"),
        (lambda data: data["scenes"][0].update(strips="strip_a_1"), "strips must be a list"),
        (
            lambda data: data["scenes"][0].update(strips=[{"id": "s", "leds": 0}]),
            "leds must be a positive integer",
        ),
        (lambda data: data["scenes"][0].update(speed=1), "unknown key speed"),
        (lambda data: data["psu"].update(scenes="strip_a"), "scenes must be a list"),
        (lambda data: data["psu"].update(scenes=["zigbee_a"]), "'zigbee_a' is not a strip scene"),
        (
            lambda data: data["psu"].update(meter_max_ma=9000),
            "meter_max_ma must be above rating_ma",
        ),
        (
            lambda data: data.update(
                scenes=[
                    {**data["scenes"][2], "id": f"z{n}", "group": f"g{n}", "lamps": [f"l{n}"]}
                    for n in range(10)
                ],
            ),
            "at most 9 scenes",
        ),
    ],
)
def test_invalid_setups_are_rejected(
    change: Callable[[dict[str, Any]], object],
    message: str,
) -> None:
    data = fixture_data()
    change(data)
    with pytest.raises(ConfigError, match=re.escape(message)):
        parse_setup(data)


def test_home_setup_loads_and_matches_the_zigbee2mqtt_sample() -> None:
    setup = load_setup(DEFAULT_PATH)
    adapters = build_adapters(setup)
    groups = {
        adapter.group for adapter in adapters.values() if isinstance(adapter, ZigbeeGroupAdapter)
    }
    sample = (ROOT / "config" / "zigbee2mqtt.yaml").read_text()
    assert groups == set(re.findall(r"friendly_name:\s*(\S+)", sample))


@pytest.mark.parametrize(
    ("scene_id", "changes", "topic", "first_owner", "second_owner"),
    [
        (
            "strip_a",
            {"topic": "zigbee2mqtt/group_a"},
            "zigbee2mqtt/group_a/set",
            "scene 'strip_a' strip command",
            "scene 'zigbee_a' Zigbee group 'group_a' command",
        ),
        (
            "zigbee_a",
            {"group": "zigbee_b/set"},
            "zigbee2mqtt/zigbee_b/set",
            "scene 'zigbee_a' Zigbee group 'zigbee_b/set' state",
            "scene 'zigbee_b' Zigbee group 'zigbee_b' command",
        ),
        (
            "zigbee_b",
            {"group": "zigbee_a_1"},
            "zigbee2mqtt/zigbee_a_1/set",
            "scene 'zigbee_a' Zigbee lamp 'zigbee_a_1' command",
            "scene 'zigbee_b' Zigbee group 'zigbee_a_1' command",
        ),
        (
            "zigbee_b",
            {"lamps": ["zigbee_a_1"]},
            "zigbee2mqtt/zigbee_a_1/set",
            "scene 'zigbee_a' Zigbee lamp 'zigbee_a_1' command",
            "scene 'zigbee_b' Zigbee lamp 'zigbee_a_1' command",
        ),
        (
            "zigbee_a",
            {"group": "group_a", "lamps": ["group_a"]},
            "zigbee2mqtt/group_a/set",
            "scene 'zigbee_a' Zigbee group 'group_a' command",
            "scene 'zigbee_a' Zigbee lamp 'group_a' command",
        ),
        (
            "strip_a",
            {"topic": "zigbee2mqtt/bridge"},
            "zigbee2mqtt/bridge/state",
            "Zigbee2MQTT bridge subscription",
            "scene 'strip_a' strip state",
        ),
        (
            "zigbee_a",
            {"group": "bridge/groups"},
            "zigbee2mqtt/bridge/groups",
            "Zigbee2MQTT bridge subscription",
            "scene 'zigbee_a' Zigbee group 'bridge/groups' state",
        ),
    ],
)
def test_mqtt_topic_collisions_report_both_owners(
    scene_id: str,
    changes: dict[str, Any],
    topic: str,
    first_owner: str,
    second_owner: str,
) -> None:
    data = fixture_data()
    scenes = {scene["id"]: scene for scene in data["scenes"]}
    scenes[scene_id].update(changes)
    with pytest.raises(ConfigError) as error:
        parse_setup(data)
    assert str(error.value) == f"MQTT topic {topic!r} is shared by {first_owner} and {second_owner}"


def test_group_response_topics_are_reserved_for_the_subscription() -> None:
    data = fixture_data()
    scenes = {scene["id"]: scene for scene in data["scenes"]}
    scenes["zigbee_a"]["group"] = "bridge/response/group/add"
    with pytest.raises(ConfigError, match="group response subscription"):
        parse_setup(data)


@pytest.mark.parametrize("wildcard", ["+", "#"])
@pytest.mark.parametrize(
    ("fields", "topic"),
    [
        (
            'kind = "zigbee"\ngroup = "group{}a"\nlamps = ["lamp_a"]',
            "zigbee2mqtt/group{}a/set",
        ),
        ('kind = "zigbee"\nlamps = ["lamp{}a"]', "zigbee2mqtt/lamp{}a/set"),
        (
            'kind = "strip"\ntopic = "shm/strip{}a"\nstrips = [{{id = "strip_a", leds = 10}}]',
            "shm/strip{}a/set",
        ),
    ],
    ids=["group", "lamp", "strip-prefix"],
)
def test_mqtt_topic_wildcards_report_scene_and_topic(
    tmp_path: Path,
    wildcard: str,
    fields: str,
    topic: str,
) -> None:
    path = tmp_path / "setup.toml"
    path.write_text(f'[[scenes]]\nid = "test_scene"\nname = "Test"\n{fields.format(wildcard)}\n')

    with pytest.raises(ConfigError) as error:
        load_setup(path)

    message = str(error.value)
    assert "scene 'test_scene'" in message
    assert f"MQTT topic {topic.format(wildcard)!r}" in message
    assert "must not contain '+' or '#'" in message


def test_equal_config_names_can_have_distinct_mqtt_topics() -> None:
    data = fixture_data()
    data["scenes"][0]["topic"] = data["scenes"][2]["group"]
    adapters = build_adapters(parse_setup(data))
    assert adapters["strip_a"].topic == "group_a/set"
    assert adapters["zigbee_a"].topic == "zigbee2mqtt/group_a/set"


def empty_scenes_data() -> dict[str, Any]:
    data = fixture_data()
    data["scenes"][1]["strips"] = []
    data["scenes"][3]["lamps"] = []
    return data


def test_scenes_may_have_no_devices() -> None:
    setup = parse_setup(empty_scenes_data())
    strip, zigbee = setup.scene("strip_b"), setup.scene("zigbee_b")
    assert (strip.devices, strip.leds) == ((), 0)
    assert zigbee.devices == ()
    public = setup.public()
    assert public["scenes"][1]["strips"] == []
    assert public["scenes"][1]["leds"] == 0
    assert public["scenes"][3]["devices"] == []


@pytest.mark.parametrize(
    "setup",
    [
        load_setup(FIXTURE),
        load_setup(DEFAULT_PATH),
        parse_setup(empty_scenes_data()),
        parse_setup({"scenes": fixture_data()["scenes"][2:]}),
    ],
    ids=["fixture", "home", "empty-scenes", "no-psu"],
)
def test_to_data_round_trips_through_json(setup: Setup) -> None:
    data = json.loads(json.dumps(setup.to_data()))
    assert parse_setup(data) == setup


def test_to_data_keeps_the_toml_shape() -> None:
    data = load_setup(FIXTURE).to_data()
    assert data["scenes"][0] == {
        "id": "strip_a",
        "name": "Strip Alpha",
        "kind": "strip",
        "topic": "shm/strip/strip_a",
        "current_limit_ma": 8000,
        "strips": [{"id": "strip_a_1", "leds": 432}],
    }
    assert "current_limit_ma" not in data["scenes"][1]
    assert data["scenes"][3] == {
        "id": "zigbee_b",
        "name": "Zigbee Bx",
        "kind": "zigbee",
        "group": "zigbee_b",
        "lamps": ["zigbee_b_1", "zigbee_b_2", "zigbee_b_3"],
    }
    assert "psu" not in parse_setup({"scenes": data["scenes"]}).to_data()
    empty = parse_setup({**data, "psu": {**data["psu"], "scenes": []}})
    assert empty.psu is not None
    assert empty.to_data()["psu"]["scenes"] == []


def test_stored_setup_wins_over_toml(tmp_path: Path) -> None:
    stored = tmp_path / "setup.json"
    assert load_setup(FIXTURE, stored) == load_setup(FIXTURE)

    saved = parse_setup(empty_scenes_data())
    save_setup(stored, saved)
    assert load_setup(FIXTURE, stored) == saved
    assert load_setup(None, stored) == saved


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "Expecting property name"),
        ("[]", "the setup must be an object"),
        ('{"scenes": []}', "at least one [[scenes]] entry"),
    ],
)
def test_broken_stored_setup_names_the_file(tmp_path: Path, text: str, message: str) -> None:
    stored = tmp_path / "setup.json"
    stored.write_text(text)
    with pytest.raises(ConfigError, match=re.escape(f"{stored}: ")) as error:
        load_setup(FIXTURE, stored)
    assert message in str(error.value)


def split(scene_id: str, parts: list[list[str]]) -> dict[str, Any]:
    data = fixture_data()
    next(scene for scene in data["scenes"] if scene["id"] == scene_id)["subscenes"] = parts
    return data


def test_subscenes_default_to_one_part_and_follow_scene_order() -> None:
    setup = load_setup(FIXTURE)
    assert setup.scene("zigbee_b").subscenes == ()
    assert setup.scene("zigbee_b").parts == (setup.scene("zigbee_b").devices,)
    assert setup.scene("zigbee_b").part_groups == ()
    assert setup.scene("strip_b").part_groups == ()
    assert parse_setup(empty_scenes_data()).scene("zigbee_b").parts == ((),)
    # One explicit part is the same as none.
    one = parse_setup(split("zigbee_b", [["zigbee_b_3", "zigbee_b_1", "zigbee_b_2"]]))
    assert one.scene("zigbee_b") == setup.scene("zigbee_b")
    assert "subscenes" not in one.to_data()["scenes"][3]


def test_subscenes_split_zigbee_and_strip_scenes() -> None:
    data = split("zigbee_b", [["zigbee_b_3", "zigbee_b_1"], ["zigbee_b_2"]])
    next(s for s in data["scenes"] if s["id"] == "strip_b")["subscenes"] = [
        ["strip_b_2"],
        ["strip_b_1"],
    ]
    setup = parse_setup(data)
    zigbee = setup.scene("zigbee_b")
    assert zigbee.parts == (("zigbee_b_1", "zigbee_b_3"), ("zigbee_b_2",))
    assert zigbee.part_groups == (
        ("zigbee_b_part1", ("zigbee_b_1", "zigbee_b_3")),
        ("zigbee_b_part2", ("zigbee_b_2",)),
    )
    assert setup.scene("strip_b").parts == (("strip_b_2",), ("strip_b_1",))
    assert setup.scene("strip_b").part_groups == ()
    public = setup.public()["scenes"]
    assert public[3]["subscenes"] == [["zigbee_b_1", "zigbee_b_3"], ["zigbee_b_2"]]
    assert public[1]["subscenes"] == [["strip_b_2"], ["strip_b_1"]]
    assert setup.to_data()["scenes"][3]["subscenes"] == [
        ["zigbee_b_1", "zigbee_b_3"],
        ["zigbee_b_2"],
    ]
    assert parse_setup(json.loads(json.dumps(setup.to_data()))) == setup


@pytest.mark.parametrize(
    ("parts", "message"),
    [
        ([["zigbee_b_1", "zigbee_b_2"]] * 2, "duplicate scene zigbee_b subscene device"),
        ([["zigbee_b_1"], ["zigbee_b_2"]], "device 'zigbee_b_3' is in no subscene"),
        ([["zigbee_b_1"], ["zigbee_b_2"], ["zigbee_b_3"], []], "1 to 3 parts, got 4"),
        ([["zigbee_b_1", "zigbee_b_2", "zigbee_b_3"], []], "a subscene must not be empty"),
        ([], "1 to 3 parts, got 0"),
        ([["zigbee_b_1", "zigbee_b_2"], ["zigbee_b_3", "ghost"]], "unknown device 'ghost'"),
        ("zigbee_b_1", "list of lists"),
        ([["zigbee_b_1", "zigbee_b_2", "zigbee_b_3"], "x"], "list of lists"),
    ],
)
def test_invalid_subscenes_are_rejected(parts: Any, message: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(message)):
        parse_setup(split("zigbee_b", parts))


def test_four_parts_are_rejected_even_when_complete() -> None:
    data = split("zigbee_a", [[f"zigbee_a_{n}"] for n in range(1, 5)] + [["zigbee_a_5"]])
    with pytest.raises(ConfigError, match="1 to 3 parts, got 5"):
        parse_setup(data)


def test_part_groups_claim_their_topics() -> None:
    data = split("zigbee_b", [["zigbee_b_1"], ["zigbee_b_2", "zigbee_b_3"]])
    scenes = {scene["id"]: scene for scene in data["scenes"]}
    scenes["zigbee_c"]["group"] = "zigbee_b_part2"
    with pytest.raises(ConfigError) as error:
        parse_setup(data)
    assert str(error.value) == (
        "MQTT topic 'zigbee2mqtt/zigbee_b_part2/set' is shared by "
        "scene 'zigbee_b' part 2 Zigbee group 'zigbee_b_part2' command and "
        "scene 'zigbee_c' Zigbee group 'zigbee_b_part2' command"
    )
    # A lamp may not take a part group's name either.
    data = split("zigbee_b", [["zigbee_b_1"], ["zigbee_b_2", "zigbee_b_3"]])
    scenes = {scene["id"]: scene for scene in data["scenes"]}
    scenes["zigbee_c"]["lamps"][0] = "zigbee_b_part1"
    with pytest.raises(ConfigError, match="zigbee_b_part1"):
        parse_setup(data)


def test_zigbee_groups_list_scene_and_part_groups_in_scene_order() -> None:
    plain = load_setup(FIXTURE)
    assert list(plain.zigbee_groups()) == [s.topic for s in plain.scenes if s.kind == "zigbee"]
    setup = parse_setup(split("zigbee_b", [["zigbee_b_3", "zigbee_b_1"], ["zigbee_b_2"]]))
    zigbee_b = setup.scene("zigbee_b")
    groups = setup.zigbee_groups()
    assert groups[zigbee_b.topic] == ("zigbee_b", zigbee_b.devices)
    assert groups["zigbee_b_part1"] == ("zigbee_b", ("zigbee_b_1", "zigbee_b_3"))
    assert groups["zigbee_b_part2"] == ("zigbee_b", ("zigbee_b_2",))
    names = list(groups)
    assert names.index("zigbee_b_part1") == names.index(zigbee_b.topic) + 1
    assert not any(s.topic in groups for s in setup.scenes if s.kind != "zigbee")
