from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.runtime import Runtime
from tests.support.asgi_client import request


def test_config_is_the_public_setup(app: FastAPI, runtime: Runtime) -> None:
    response = request(app, "GET", "/api/config")
    assert response.status_code == 200
    assert response.json() == runtime.setup.public()


def test_state_lists_zones_library_and_connection(app: FastAPI) -> None:
    body = request(app, "GET", "/api/state").json()
    assert set(body) == {"zones", "library", "mqtt_connected"}
    assert body["mqtt_connected"] is True
    assert body["library"] == {"slots": 8, "presets": {}, "schedule": {}}
    assert body["zones"]["zigbee_a"]["active"] == body["zones"]["zigbee_a"]["devices"]


def test_patch_returns_the_changed_zone(app: FastAPI) -> None:
    response = request(app, "PATCH", "/api/zones/strip_a", json={"power": True, "hue": 181.125})
    assert response.status_code == 200
    zone = response.json()
    assert (zone["power"], zone["hue"], zone["revision"], zone["pending"]) == (
        True,
        181.125,
        1,
        False,
    )


def test_patch_errors_keep_their_status_and_detail(app: FastAPI) -> None:
    cases = [
        ("/api/zones/nope", {"power": True}, 404, "Unknown zone"),
        (
            "/api/zones/zigbee_a",
            {"effect": "pulse"},
            422,
            "Effects are only available for strip scenes",
        ),
        ("/api/zones/strip_a", {"effect": "strobe"}, 422, "Unknown effect"),
        ("/api/zones/strip_a", {"active": []}, 422, "Lamps are only selectable for Zigbee scenes"),
        ("/api/zones/zigbee_a", {"active": None}, 422, "active must be a list of lamps"),
        ("/api/zones/zigbee_a", {"disabled": ["x"]}, 422, "Unknown device: x"),
    ]
    for path, body, status, detail in cases:
        response = request(app, "PATCH", path, json=body)
        assert (response.status_code, response.json()) == (status, {"detail": detail})


def test_patch_body_is_validated(app: FastAPI) -> None:
    assert request(app, "PATCH", "/api/zones/strip_a", json={}).status_code == 422
    assert request(app, "PATCH", "/api/zones/strip_a", json={"speed": 1}).status_code == 422


def test_disabling_a_lamp_drops_it_from_the_mask(app: FastAPI, runtime: Runtime) -> None:
    zone = request(app, "PATCH", "/api/zones/zigbee_b", json={"disabled": ["zigbee_b_2"]}).json()
    assert zone["disabled"] == ["zigbee_b_2"]
    assert zone["active"] == ["zigbee_b_1", "zigbee_b_3"]
    assert runtime.library.disabled == {"zigbee_b": ["zigbee_b_2"]}


def test_presets_save_load_and_clear(app: FastAPI) -> None:
    request(app, "PATCH", "/api/zones/zigbee_a", json={"hue": 200, "active": ["zigbee_a_2"]})
    saved = request(app, "PUT", "/api/zones/zigbee_a/presets/2", json={"name": "night"})
    assert saved.json() == {
        "name": "NIGHT",
        "state": {
            "power": False,
            "hue": 200.0,
            "saturation": 100.0,
            "brightness": 60.0,
            "active": ["zigbee_a_2"],
        },
    }
    request(app, "PATCH", "/api/zones/zigbee_a", json={"hue": 10, "active": ["zigbee_a_1"]})
    loaded = request(app, "POST", "/api/zones/zigbee_a/presets/2/load").json()
    assert (loaded["hue"], loaded["active"], loaded["preset"]) == (200.0, ["zigbee_a_2"], 2)

    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/2").status_code == 204
    missing = request(app, "POST", "/api/zones/zigbee_a/presets/2/load")
    assert (missing.status_code, missing.json()) == (404, {"detail": "Empty slot"})
    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/2").status_code == 404
    assert request(app, "PUT", "/api/zones/zigbee_a/presets/9", json={}).status_code == 422
    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/0").status_code == 422
    assert request(app, "POST", "/api/zones/zigbee_a/presets/0/load").status_code == 422
    assert request(app, "PUT", "/api/zones/nope/presets/1", json={}).status_code == 404


def test_schedule_add_update_and_remove(app: FastAPI) -> None:
    entry = {"time": "07:30", "days": [1, 0], "action": {"preset": 1}}
    created = request(app, "POST", "/api/zones/strip_a/schedule", json=entry).json()
    assert created == {**entry, "id": created["id"], "days": [0, 1], "enabled": True}

    path = f"/api/zones/strip_a/schedule/{created['id']}"
    updated = request(app, "PUT", path, json={**entry, "enabled": False}).json()
    assert updated["enabled"] is False
    assert request(app, "PUT", path, json={"time": "x"}).status_code == 422
    assert request(app, "POST", "/api/zones/strip_a/schedule", json={}).status_code == 422
    assert request(app, "DELETE", path).status_code == 204
    gone = request(app, "PUT", path, json=entry)
    assert (gone.status_code, gone.json()) == (404, {"detail": "Unknown entry"})
    assert request(app, "DELETE", path).status_code == 404


def test_websocket_sends_state_now_and_after_changes(app: FastAPI) -> None:
    client = TestClient(app)
    with client.websocket_connect("/api/ws") as websocket:
        first = websocket.receive_json()
        assert first["type"] == "state"
        assert first["zones"]["strip_a"]["power"] is False
        client.patch("/api/zones/strip_a", json={"power": True})
        assert websocket.receive_json()["zones"]["strip_a"]["power"] is True
