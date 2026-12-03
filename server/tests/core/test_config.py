import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from shm.core.config import DEFAULT_PATH, ConfigError, load_setup, parse_setup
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
        "leds": 432,
        "strips": [{"id": "strip_a_1", "leds": 432}],
        "current_limit_ma": 8000,
    }
    assert public["scenes"][2] == {
        "id": "zigbee_a",
        "name": "Zigbee Alpha",
        "kind": "zigbee",
        "devices": [f"zigbee_a_{n}" for n in range(1, 6)],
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
        (lambda data: data["scenes"][2].update(lamps=[]), "lamps must be a non-empty list"),
        (
            lambda data: data["scenes"][0].update(strips=[{"id": "s", "leds": 0}]),
            "leds must be a positive integer",
        ),
        (lambda data: data["scenes"][0].update(speed=1), "unknown key speed"),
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
    sample = (ROOT / "deploy" / "zigbee2mqtt" / "configuration.yaml").read_text()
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
