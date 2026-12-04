from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from shm.api.models import DeviceInfo, SetupConfig
from shm.core.config import SETUP_FILE, load_setup
from shm.core.env import EnvSettings
from shm.core.mqtt_topics import BRIDGE_DEVICES, BRIDGE_STATE
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.library import Library
from shm.services.setup_editor import scene_id_for
from tests.support.asgi_client import request
from tests.support.setup import SETUP

HEADER = "X-SHM-Instance-ID"


def current(app: FastAPI) -> Runtime:
    runtime: Runtime = app.state.host.runtime
    return runtime


def scenes(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {scene["id"]: scene for scene in body["scenes"]}


def test_create_scene_derives_a_unique_id(app: FastAPI, runtime: Runtime, tmp_path: Path) -> None:
    created = request(app, "POST", "/api/setup/scenes", json={"name": " Strip A ", "kind": "strip"})
    assert created.status_code == 200
    body = created.json()
    assert SetupConfig.model_validate(body).model_dump(exclude_unset=True) == body
    assert body["scenes"][-1] == {
        "id": "strip_a_2",
        "name": "Strip A",
        "kind": "strip",
        "devices": [],
        "subscenes": [[]],
        "leds": 0,
        "strips": [],
        "current_limit_ma": None,
    }
    replaced = current(app)
    assert replaced is not runtime
    assert created.headers[HEADER] == replaced.panels.instance_id != runtime.panels.instance_id
    assert request(app, "GET", "/api/config").json() == body
    assert load_setup(None, tmp_path / SETUP_FILE) == replaced.setup
    assert replaced.controller.zone("strip_a_2").json()["devices"] == []

    zigbee = request(
        app,
        "POST",
        "/api/setup/scenes",
        json={"name": "Desk", "kind": "zigbee", "id": "desk"},
    ).json()
    assert scenes(zigbee)["desk"] == {
        "id": "desk",
        "name": "Desk",
        "kind": "zigbee",
        "devices": [],
        "subscenes": [[]],
    }
    # The group of a new Zigbee scene is its id, which must not be a lamp's name.
    clash = request(app, "POST", "/api/setup/scenes", json={"name": "Zigbee A 2", "kind": "zigbee"})
    assert clash.status_code == 422
    assert "zigbee_a_2" in clash.json()["detail"]


def test_scene_id_from_a_name() -> None:
    assert scene_id_for("Living Room!", []) == "living_room"
    assert scene_id_for("Кухня", ["scene", "scene_2"]) == "scene_3"


def test_edit_scene_fields(app: FastAPI) -> None:
    url = "/api/setup/scenes"
    zigbee = request(
        app,
        "PATCH",
        f"{url}/zigbee_b",
        json={"name": "Hall", "lamps": ["zigbee_b_3", "zigbee_b_1", "new_lamp"]},
    ).json()
    assert scenes(zigbee)["zigbee_b"]["name"] == "Hall"
    assert scenes(zigbee)["zigbee_b"]["devices"] == ["zigbee_b_3", "zigbee_b_1", "new_lamp"]

    strip = request(
        app,
        "PATCH",
        f"{url}/strip_a",
        json={"strips": [{"id": "s1", "leds": 10}, {"id": "s2", "leds": 5}], "psu": False},
    ).json()
    assert scenes(strip)["strip_a"]["leds"] == 15
    assert strip["psu"]["scenes"] == ["strip_b"]
    cleared = request(app, "PATCH", f"{url}/strip_a", json={"current_limit_ma": None}).json()
    assert scenes(cleared)["strip_a"]["current_limit_ma"] is None
    limited = request(app, "PATCH", f"{url}/strip_a", json={"current_limit_ma": 500}).json()
    assert scenes(limited)["strip_a"]["current_limit_ma"] == 500
    fed = request(app, "PATCH", f"{url}/strip_a", json={"psu": True}).json()
    assert fed["psu"]["scenes"] == ["strip_b", "strip_a"]
    for scene_id in ("strip_a", "strip_b"):
        off = request(app, "PATCH", f"{url}/{scene_id}", json={"psu": False}).json()
    assert off["psu"]["scenes"] == []
    back = request(app, "PATCH", f"{url}/strip_a", json={"psu": True}).json()
    assert back["psu"]["scenes"] == ["strip_a"]


def test_delete_scene_and_its_power_supply_feed(app: FastAPI) -> None:
    url = "/api/setup/scenes"
    body = request(app, "DELETE", f"{url}/strip_a").json()
    assert "strip_a" not in scenes(body)
    assert body["psu"]["scenes"] == ["strip_b"]
    body = request(app, "DELETE", f"{url}/strip_b").json()
    assert body["psu"]["scenes"] == []
    assert list(scenes(body)) == ["zigbee_a", "zigbee_b", "zigbee_c"]
    created = request(app, "POST", url, json={"name": "S", "kind": "strip"}).json()
    assert created["psu"]["scenes"] == []
    fed = request(app, "PATCH", f"{url}/s", json={"psu": True}).json()
    assert fed["psu"]["scenes"] == ["s"]
    for scene_id in ("zigbee_a", "zigbee_b", "zigbee_c"):
        assert request(app, "DELETE", f"{url}/{scene_id}").is_success
    last = request(app, "DELETE", f"{url}/s")
    assert last.status_code == 422


def test_order_scenes(app: FastAPI) -> None:
    ids = ["zigbee_c", "strip_a", "zigbee_a", "strip_b", "zigbee_b"]
    body = request(app, "PUT", "/api/setup/order", json={"ids": ids}).json()
    assert list(scenes(body)) == ids
    for invalid in (ids[:-1], [*ids[:-1], "zigbee_c"], [*ids, "x"]):
        rejected = request(app, "PUT", "/api/setup/order", json={"ids": invalid})
        assert rejected.status_code == 422


@pytest.mark.parametrize(
    "case",
    [
        ("PATCH", "/api/setup/scenes/zigbee_b", {"lamps": ["zigbee_a_1"]}, 422),
        ("PATCH", "/api/setup/scenes/strip_b", {"strips": [{"id": "strip_a_1", "leds": 1}]}, 422),
        ("PATCH", "/api/setup/scenes/zigbee_b", {"strips": []}, 422),
        ("PATCH", "/api/setup/scenes/strip_b", {"lamps": []}, 422),
        ("PATCH", "/api/setup/scenes/strip_b", {"current_limit_ma": 0}, 422),
        ("PATCH", "/api/setup/scenes/strip_b", {"name": " "}, 422),
        ("PATCH", "/api/setup/scenes/strip_b", {}, 422),
        ("PATCH", "/api/setup/scenes/zigbee_b", {"psu": True}, 422),
        ("PATCH", "/api/setup/scenes/nope", {"name": "x"}, 404),
        ("DELETE", "/api/setup/scenes/nope", None, 404),
        ("POST", "/api/setup/scenes", {"name": "x", "kind": "zigbee", "id": "strip_a"}, 422),
        ("POST", "/api/setup/scenes", {"name": "x", "kind": "zigbee", "id": "Bad"}, 422),
        ("POST", "/api/setup/scenes", {"name": "", "kind": "zigbee"}, 422),
        ("POST", "/api/setup/scenes", {"name": "x", "kind": "other"}, 422),
    ],
)
def test_invalid_edits_change_nothing(
    app: FastAPI,
    runtime: Runtime,
    tmp_path: Path,
    case: tuple[str, str, object, int],
) -> None:
    method, url, body, status = case
    rejected = request(app, method, url, json=body)
    assert rejected.status_code == status
    assert current(app) is runtime
    assert not runtime.panels.closed
    assert not (tmp_path / SETUP_FILE).exists()


def test_a_tenth_scene_is_rejected(app: FastAPI) -> None:
    for index in range(4):
        assert request(
            app,
            "POST",
            "/api/setup/scenes",
            json={"name": f"Extra {index}", "kind": "zigbee"},
        ).is_success
    full = current(app)
    rejected = request(app, "POST", "/api/setup/scenes", json={"name": "Ten", "kind": "strip"})
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == "at most 9 scenes are supported, got 10"
    assert current(app) is full


def test_setup_edits_reject_a_stale_instance(
    app: FastAPI,
    runtime: Runtime,
    tmp_path: Path,
) -> None:
    cases = [
        ("POST", "/api/setup/scenes", {"name": "New", "kind": "zigbee"}),
        ("PATCH", "/api/setup/scenes/zigbee_a", {"name": "Renamed"}),
        ("DELETE", "/api/setup/scenes/zigbee_a", None),
        ("PUT", "/api/setup/order", {"ids": [scene.id for scene in reversed(SETUP.scenes)]}),
    ]
    for method, url, body in cases:
        rejected = request(app, method, url, json=body, headers={HEADER: "previous"})
        assert rejected.status_code == 409
        assert rejected.headers[HEADER] == runtime.panels.instance_id
        assert current(app) is runtime
        assert not (tmp_path / SETUP_FILE).exists()

    accepted = request(
        app,
        "DELETE",
        "/api/setup/scenes/zigbee_a",
        headers={HEADER: runtime.panels.instance_id},
    )
    assert accepted.is_success
    stale = request(
        app,
        "PATCH",
        "/api/setup/scenes/zigbee_b",
        json={"name": "x"},
        headers={HEADER: runtime.panels.instance_id},
    )
    assert stale.status_code == 409
    assert stale.headers[HEADER] == accepted.headers[HEADER]


def test_demo_devices_list_the_configured_lamps(app: FastAPI) -> None:
    response = request(app, "GET", "/api/devices")
    assert response.status_code == 200
    devices = [DeviceInfo.model_validate(device) for device in response.json()]
    assert len(devices) == 11
    assert devices[0] == DeviceInfo(name="zigbee_a_1", ieee=None, model=None, scene="zigbee_a")


def light(ieee: str, name: str, model: str = "TS0505B") -> dict[str, object]:
    return {
        "ieee_address": ieee,
        "friendly_name": name,
        "definition": {"model": model, "exposes": [{"type": "light", "features": []}]},
    }


def test_devices_come_from_the_bridge(tmp_path: Path) -> None:
    env = EnvSettings(shm_data=tmp_path)
    runtime = Runtime(env, SETUP, Library.open(SETUP, tmp_path))
    app = create_app(runtime)
    controller = runtime.controller
    unavailable = request(app, "GET", "/api/devices")
    assert (unavailable.status_code, unavailable.json()) == (
        503,
        {"detail": "Zigbee bridge is unavailable"},
    )
    controller.handle_report(BRIDGE_STATE, {"state": "online"})
    assert request(app, "GET", "/api/devices").status_code == 503

    controller.handle_report(
        BRIDGE_DEVICES,
        [
            {"ieee_address": "0x00", "friendly_name": "Coordinator", "type": "Coordinator"},
            light("0x02", "spare"),
            light("0x01", "zigbee_b_2", "LED1545G12"),
            {
                "ieee_address": "0x03",
                "friendly_name": "sensor",
                "definition": {"model": "WSDCGQ11LM", "exposes": [{"type": "numeric"}]},
            },
            {"ieee_address": "0x04", "friendly_name": "unsupported", "definition": None},
        ],
    )
    assert request(app, "GET", "/api/devices").json() == [
        {"name": "spare", "ieee": "0x02", "model": "TS0505B", "scene": None},
        {"name": "zigbee_b_2", "ieee": "0x01", "model": "LED1545G12", "scene": "zigbee_b"},
    ]
    assert controller.bridge.device_names == {
        "0x00": "Coordinator",
        "0x02": "spare",
        "0x01": "zigbee_b_2",
        "0x03": "sensor",
        "0x04": "unsupported",
    }

    controller.handle_report(BRIDGE_STATE, {"state": "offline"})
    assert request(app, "GET", "/api/devices").status_code == 503


def test_edit_subscenes_keeps_the_partition_consistent(app: FastAPI) -> None:
    url = "/api/setup/scenes/zigbee_a"
    lamps = [f"zigbee_a_{n}" for n in range(1, 6)]

    def patch(**changes: Any) -> dict[str, Any]:
        response = request(app, "PATCH", url, json=changes)
        assert response.status_code == 200, response.text
        return scenes(response.json())["zigbee_a"]

    scene = patch(subscenes=[lamps[:2], lamps[2:]])
    assert scene["subscenes"] == [lamps[:2], lamps[2:]]
    assert [name for name, _ in current(app).setup.scene("zigbee_a").part_groups] == [
        "group_a_part1",
        "group_a_part2",
    ]
    # A removed lamp leaves its part; a new lamp joins part 1.
    scene = patch(lamps=[*lamps[1:], "fresh"])
    assert scene["subscenes"] == [[lamps[1], "fresh"], lamps[2:]]
    # A part that loses its last lamp vanishes; one part left means no split.
    scene = patch(lamps=[lamps[1], "fresh"])
    assert scene["subscenes"] == [[lamps[1], "fresh"]]
    assert "subscenes" not in current(app).setup.to_data()["scenes"][2]
    # Without a split a lamp change leaves no partition either.
    assert patch(lamps=["fresh"])["subscenes"] == [["fresh"]]
    # Subscenes and lamps in one request are validated together.
    scene = patch(lamps=["a", "b", "c"], subscenes=[["a"], ["b"], ["c"]])
    assert scene["subscenes"] == [["a"], ["b"], ["c"]]
    assert patch(lamps=[])["subscenes"] == [[]]
    for bad in ([["x"]], [["a"], []], [["a"], ["b"], ["c"], ["d"]]):
        response = request(app, "PATCH", url, json={"subscenes": bad})
        assert response.status_code == 422


def test_edit_subscenes_of_a_strip_scene(app: FastAPI) -> None:
    url = "/api/setup/scenes/strip_b"
    body = request(app, "PATCH", url, json={"subscenes": [["strip_b_1"], ["strip_b_2"]]}).json()
    assert scenes(body)["strip_b"]["subscenes"] == [["strip_b_1"], ["strip_b_2"]]
    body = request(app, "PATCH", url, json={"strips": [{"id": "n", "leds": 5}]}).json()
    assert scenes(body)["strip_b"]["subscenes"] == [["n"]]
