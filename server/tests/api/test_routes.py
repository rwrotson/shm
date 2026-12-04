import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from starlette.types import Message
from starlette.websockets import WebSocket

from shm.api.models import PresetResponse, SceneState, ScheduleEntry, SetupConfig, StateResponse
from shm.api.ws import routes as ws_routes
from shm.core.config import SETUP_FILE, parse_setup, save_setup
from shm.devices.zones import PART_FIELDS
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.library_models import Preset
from tests.support.asgi_client import request
from tests.support.parts import body, zone_patch
from tests.support.setup import BRIDGE_DEVICE_LIST, FIXTURE, group_report


def test_config_is_the_public_setup(app: FastAPI, runtime: Runtime) -> None:
    response = request(app, "GET", "/api/config")
    assert response.status_code == 200
    assert response.headers["X-SHM-Instance-ID"] == runtime.panels.instance_id
    assert response.json() == runtime.setup.public()
    assert (
        SetupConfig.model_validate(response.json()).model_dump(exclude_unset=True)
        == response.json()
    )

    scenes = {scene["id"]: scene for scene in response.json()["scenes"]}
    assert scenes["strip_b"]["strips"] == [
        {"id": "strip_b_1", "leds": 280},
        {"id": "strip_b_2", "leds": 320},
    ]
    assert scenes["strip_b"]["leds"] == 600
    assert "strips" not in scenes["zigbee_a"]


def test_state_lists_zones_library_and_connection(app: FastAPI) -> None:
    body = request(app, "GET", "/api/state").json()
    assert StateResponse.model_validate(body).model_dump(exclude_unset=True) == body
    assert set(body) == {"zones", "library", "mqtt_connected", "sync"}
    assert body["mqtt_connected"] is True
    assert body["sync"] == request(app, "GET", "/api/state").json()["sync"]
    assert body["library"] == {
        "slots": 8,
        "max_schedule": 6,
        "name_length": 12,
        "presets": {},
        "schedule": {},
    }
    assert body["zones"]["zigbee_a"]["active"] == body["zones"]["zigbee_a"]["devices"]


def test_patch_returns_the_changed_zone(app: FastAPI) -> None:
    response = request(app, "PATCH", "/api/zones/strip_a", json=body(power=True, hue=181.125))
    assert response.status_code == 200
    assert (
        response.headers["X-SHM-Instance-ID"]
        == (request(app, "GET", "/api/state").json()["sync"]["instance_id"])
    )
    zone = response.json()
    assert SceneState.model_validate(zone).model_dump() == zone
    assert (zone["power"], zone["parts"][0]["hue"], zone["revision"], zone["pending"]) == (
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
            body(effect="pulse"),
            422,
            "Effects are only available for strip scenes",
        ),
        ("/api/zones/zigbee_a", {"parts": {"2": {"hue": 1}}}, 422, "Unknown part: 2"),
        ("/api/zones/zigbee_a", {"parts": {"0": {"hue": 1}}}, 422, "Unknown part: 0"),
        ("/api/zones/strip_a", {"parts": {"x": {}}}, 422, "Unknown part: x"),
        ("/api/zones/strip_a", {"active": []}, 422, "Lamps are only selectable for Zigbee scenes"),
        ("/api/zones/zigbee_a", {"disabled": ["x"]}, 422, "Unknown device: x"),
        ("/api/zones/zigbee_a", {"lamps": {"x": {"hue": 1}}}, 422, "Unknown lamp: x"),
        (
            "/api/zones/strip_a",
            {"lamps": {}},
            422,
            "Lamp parameters are only available for Zigbee scenes",
        ),
    ]
    for path, payload, status, detail in cases:
        response = request(app, "PATCH", path, json=payload)
        assert (response.status_code, response.json()) == (status, {"detail": detail})


def test_patch_body_is_validated(app: FastAPI) -> None:
    assert request(app, "PATCH", "/api/zones/strip_a", json={}).status_code == 422
    assert request(app, "PATCH", "/api/zones/strip_a", json={"speed": 1}).status_code == 422


@pytest.mark.parametrize(
    "field",
    ["power", "hue", "saturation", "brightness", "velocity", "active", "disabled"],
)
def test_patch_rejects_explicit_null_without_mutating(app: FastAPI, field: str) -> None:
    scene = "/api/zones/zigbee_a"
    before = request(app, "GET", "/api/state").json()
    payload = {"power": True, "disabled": ["zigbee_a_1"], **body(**{field: None})}

    rejected = request(app, "PATCH", scene, json=payload)

    assert rejected.status_code == 422
    loc = ["body", field] if field not in PART_FIELDS else ["body", "parts", "1", field]
    assert rejected.json()["detail"][0]["loc"] == loc
    assert request(app, "GET", "/api/state").json() == before


@pytest.mark.parametrize("value", ["-1", "101", str(10**400), str(-(10**400)), "1e400"])
def test_patch_rejects_out_of_range_numbers_without_mutating(
    app: FastAPI,
    runtime: Runtime,
    value: str,
) -> None:
    scene = "/api/zones/zigbee_a"
    assert request(app, "PUT", f"{scene}/presets/1", json={}).is_success
    before = request(app, "GET", "/api/state").json()
    assert runtime.library.path is not None
    persisted = runtime.library.path.read_bytes()

    rejected = request(
        app,
        "PATCH",
        scene,
        headers={"Content-Type": "application/json"},
        content=f'{{"parts": {{"1": {{"brightness": {value}}}}}, "disabled": ["zigbee_a_1"]}}',
    )

    assert rejected.status_code == 422
    assert rejected.json()["detail"][0]["loc"] == ["body", "parts", "1", "brightness"]
    assert request(app, "GET", "/api/state").json() == before
    assert runtime.library.path.read_bytes() == persisted


def test_strip_patch_validates_effect(app: FastAPI) -> None:
    path = "/api/zones/strip_a"
    for effect in ("solid", "rainbow", "pulse", "chase", None):
        response = request(app, "PATCH", path, json=body(effect=effect))
        assert response.status_code == 200
        assert SceneState.model_validate(response.json()).parts[0].effect == effect

    assert request(app, "PATCH", path, json=body(effect="pulse")).is_success
    changed = request(app, "PATCH", path, json=body(brightness=55))
    assert changed.status_code == 200
    assert changed.json()["parts"][0]["effect"] == "pulse"

    before = request(app, "GET", "/api/state").json()
    rejected = request(app, "PATCH", path, json=body(effect="strobe", power=True))
    assert rejected.status_code == 422
    assert rejected.json()["detail"][0]["loc"] == ["body", "parts", "1", "effect"]
    assert request(app, "GET", "/api/state").json() == before


def test_mutations_reject_a_stale_instance(app: FastAPI, runtime: Runtime) -> None:
    scene = "/api/zones/zigbee_a"
    instance = runtime.panels.instance_id
    header = "X-SHM-Instance-ID"
    entry = {"time": "00:00", "days": [0], "action": {"power": False}}
    assert request(app, "PUT", f"{scene}/presets/1", json={}, headers={header: instance}).is_success
    created = request(app, "POST", f"{scene}/schedule", json=entry).json()
    schedule = f"{scene}/schedule/{created['id']}"
    before = request(app, "GET", "/api/state").json()
    assert runtime.library.path is not None
    persisted = runtime.library.path.read_bytes()

    cases = [
        ("PATCH", scene, {"power": True, "disabled": ["zigbee_a_1"]}),
        ("PUT", f"{scene}/presets/1", {"name": "stale"}),
        ("DELETE", f"{scene}/presets/1", None),
        ("POST", f"{scene}/presets/1/load", None),
        ("POST", f"{scene}/schedule", entry),
        ("PUT", schedule, {**entry, "time": "01:00"}),
        ("DELETE", schedule, None),
    ]
    for method, url, payload in cases:
        rejected = request(app, method, url, json=payload, headers={header: "previous"})
        assert rejected.status_code == 409
        assert rejected.headers[header] == instance
        assert request(app, "GET", "/api/state").json() == before
        assert runtime.library.path.read_bytes() == persisted


def test_disabling_a_lamp_drops_it_from_the_mask(app: FastAPI, runtime: Runtime) -> None:
    zone = request(app, "PATCH", "/api/zones/zigbee_b", json={"disabled": ["zigbee_b_2"]}).json()
    assert zone["disabled"] == ["zigbee_b_2"]
    assert zone["active"] == ["zigbee_b_1", "zigbee_b_3"]
    assert runtime.library.disabled == {"zigbee_b": ["zigbee_b_2"]}


def test_lamp_parameters_patch_and_presets(app: FastAPI, runtime: Runtime) -> None:
    url = "/api/zones/zigbee_a"
    lamps = {"zigbee_a_2": {"hue": 90.0}}
    zone = request(app, "PATCH", url, json={"lamps": lamps}).json()
    assert SceneState.model_validate(zone).model_dump(exclude_unset=True) == zone
    assert zone["lamps"] == lamps
    invalid = {"lamps": {"zigbee_a_2": {"hue": 400}}}
    assert request(app, "PATCH", url, json=invalid).status_code == 422
    request(app, "PUT", f"{url}/presets/1", json={})
    request(app, "PATCH", url, json={"lamps": {}})
    assert request(app, "POST", f"{url}/presets/1/load").json()["lamps"] == lamps
    # A preset saved before per-device values resets them.
    runtime.library.presets["zigbee_a"][2] = Preset(None, {**zone["parts"][0], "power": False})
    assert request(app, "POST", f"{url}/presets/2/load").json()["lamps"] == {}


def test_presets_save_load_and_clear(app: FastAPI) -> None:
    request(app, "PATCH", "/api/zones/zigbee_a", json=body(hue=200, active=["zigbee_a_2"]))
    saved = request(app, "PUT", "/api/zones/zigbee_a/presets/2", json={"name": "night"})
    assert (
        PresetResponse.model_validate(saved.json()).model_dump(exclude_unset=True) == saved.json()
    )
    lamp = {"hue": 200.0, "saturation": 100.0, "brightness": 60.0}
    assert saved.json() == {
        "name": "NIGHT",
        "state": {
            "power": False,
            "devices": {f"zigbee_a_{n}": lamp for n in range(1, 6)},
            "active": ["zigbee_a_2"],
        },
    }
    request(app, "PATCH", "/api/zones/zigbee_a", json=body(hue=10, active=["zigbee_a_1"]))
    loaded = request(app, "POST", "/api/zones/zigbee_a/presets/2/load").json()
    assert SceneState.model_validate(loaded).model_dump() == loaded
    assert (loaded["parts"][0]["hue"], loaded["active"], loaded["preset"]) == (
        200.0,
        ["zigbee_a_2"],
        2,
    )

    assert request(app, "PUT", "/api/zones/zigbee_a/presets/1", json={}).status_code == 200
    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/1").status_code == 204
    before = request(app, "GET", "/api/state").json()
    assert before["zones"]["zigbee_a"]["preset"] == 2
    with patch("shm.core.files.os.replace", side_effect=OSError("disk unavailable")):
        assert request(app, "DELETE", "/api/zones/zigbee_a/presets/2").status_code == 500
    assert request(app, "GET", "/api/state").json() == before

    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/2").status_code == 204
    cleared = request(app, "GET", "/api/state").json()["zones"]["zigbee_a"]
    assert cleared == {**loaded, "preset": None}
    missing = request(app, "POST", "/api/zones/zigbee_a/presets/2/load")
    assert (missing.status_code, missing.json()) == (404, {"detail": "Empty slot"})
    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/2").status_code == 404
    assert request(app, "PUT", "/api/zones/zigbee_a/presets/2", json={}).status_code == 200
    assert request(app, "GET", "/api/state").json()["zones"]["zigbee_a"]["preset"] is None
    assert request(app, "PUT", "/api/zones/zigbee_a/presets/9", json={}).status_code == 422
    assert request(app, "DELETE", "/api/zones/zigbee_a/presets/0").status_code == 422
    assert request(app, "POST", "/api/zones/zigbee_a/presets/0/load").status_code == 422
    assert request(app, "PUT", "/api/zones/nope/presets/1", json={}).status_code == 404


def test_load_rejects_legacy_preset_with_unknown_effect(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("SHM_CONFIG", str(FIXTURE))
    monkeypatch.setenv("SHM_DATA", str(tmp_path))
    monkeypatch.setenv("SHM_DEMO", "1")
    preset = {
        "name": "OLD",
        "state": {
            "power": True,
            "hue": 30,
            "saturation": 100,
            "brightness": 80,
            "effect": "strobe",
            "velocity": 50,
        },
    }
    library = tmp_path / "library.json"
    persisted = json.dumps({"presets": {"strip_a": {"1": preset}}}).encode()
    library.write_bytes(persisted)
    app = create_app()
    before = request(app, "GET", "/api/state").json()
    shown = before["library"]["presets"]["strip_a"]["1"]
    legacy_values = {
        "hue": 30,
        "saturation": 100,
        "brightness": 80,
        "effect": "strobe",
        "velocity": 50,
    }
    assert shown == {
        "name": "OLD",
        "state": {"power": True, "devices": {"strip_a_1": legacy_values}},
    }

    rejected = request(app, "POST", "/api/zones/strip_a/presets/1/load")
    assert rejected.status_code == 422
    assert rejected.json()["detail"].startswith("Invalid preset 1: effect:")
    assert request(app, "GET", "/api/state").json() == before
    assert library.read_bytes() == persisted


def test_demo_library_is_isolated_when_switching_modes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("SHM_CONFIG", str(FIXTURE))
    monkeypatch.setenv("SHM_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SHM_DATA", "")  # Compose passes an empty string by default.
    monkeypatch.setenv("SHM_DEMO", "0")
    preset = "/api/zones/strip_a/presets/1"
    live = create_app()
    assert request(live, "PUT", preset, json={"name": "Live"}).is_success
    live_file = tmp_path / "shm" / "library.json"
    live_bytes = live_file.read_bytes()

    monkeypatch.setenv("SHM_DEMO", "1")
    demo = create_app()
    assert request(demo, "GET", "/api/state").json()["library"]["presets"] == {}
    assert request(demo, "PUT", preset, json={"name": "Demo"}).is_success
    assert (tmp_path / "shm-demo" / "library.json").is_file()
    demo_presets = request(create_app(), "GET", "/api/state").json()["library"]["presets"]
    assert demo_presets["strip_a"]["1"]["name"] == "DEMO"
    assert live_file.read_bytes() == live_bytes

    monkeypatch.setenv("SHM_DEMO", "0")
    live_presets = request(create_app(), "GET", "/api/state").json()["library"]["presets"]
    assert live_presets["strip_a"]["1"]["name"] == "LIVE"


def test_schedule_add_update_and_remove(app: FastAPI) -> None:
    entry = {"time": "00:00", "days": [1, 0], "action": {"preset": 1}}
    schedule = "/api/zones/strip_a/schedule"
    assert request(app, "POST", schedule, json={**entry, "id": "x"}).status_code == 422
    response = request(app, "POST", schedule, json=entry)
    assert response.status_code == 200
    created = response.json()
    assert ScheduleEntry.model_validate(created).model_dump() == created
    assert created == {**entry, "id": created["id"], "days": [0, 1], "enabled": True}

    path = f"/api/zones/strip_a/schedule/{created['id']}"
    off = {"time": "23:59", "days": [6], "action": {"power": False}, "enabled": False}
    assert request(app, "PUT", path, json={**off, "id": created["id"]}).status_code == 422
    response = request(app, "PUT", path, json=off)
    assert response.status_code == 200
    updated = response.json()
    assert ScheduleEntry.model_validate(updated).model_dump() == updated
    assert updated == {**off, "id": created["id"]}
    assert request(app, "PUT", path, json={"time": "x"}).status_code == 422
    assert request(app, "POST", schedule, json={}).status_code == 422
    assert request(app, "DELETE", path).status_code == 204
    gone = request(app, "PUT", path, json=entry)
    assert (gone.status_code, gone.json()) == (404, {"detail": "Unknown entry"})
    assert request(app, "DELETE", path).status_code == 404


def test_schedule_create_key_matches_normalized_input_at_capacity(
    app: FastAPI,
    runtime: Runtime,
) -> None:
    path = "/api/zones/strip_a/schedule"
    body = {"time": "07:30", "days": [1, 0], "action": {"power": False}}
    headers = {"Idempotency-Key": "first-create"}
    created = request(app, "POST", path, json=body, headers=headers).json()
    independent = request(
        app,
        "POST",
        path,
        json=body,
        headers={"Idempotency-Key": "second-create"},
    ).json()
    assert independent["id"] != created["id"]
    for _ in range(4):
        assert request(app, "POST", path, json=body).status_code == 200
    before = request(app, "GET", "/api/state").json()
    entries = before["library"]["schedule"]["strip_a"]
    assert len({entry["id"] for entry in entries}) == 6
    assert entries[:2] == [created, independent]
    assert all(ScheduleEntry.model_validate(entry).model_dump() == entry for entry in entries)
    assert runtime.library.path is not None
    persisted = runtime.library.path.read_bytes()

    retry = request(
        app,
        "POST",
        path,
        json={**body, "days": [0, 1], "enabled": True},
        headers=headers,
    )
    assert (retry.status_code, retry.json()) == (200, created)
    changed = {**body, "time": "08:00"}
    conflict = request(app, "POST", path, json=changed, headers=headers)
    assert conflict.status_code == 409
    assert "X-SHM-Instance-ID" not in conflict.headers
    assert request(app, "GET", "/api/state").json() == before
    assert runtime.library.path.read_bytes() == persisted

    entry_path = f"{path}/{created['id']}"
    updated = request(app, "PUT", entry_path, json=changed).json()
    assert request(app, "POST", path, json=body, headers=headers).json() == updated
    assert request(app, "POST", path, json=changed, headers=headers).status_code == 409
    assert request(app, "DELETE", entry_path).status_code == 204
    recreated = request(app, "POST", path, json=body, headers=headers)
    assert recreated.status_code == 200
    assert recreated.json()["id"] != created["id"]


@pytest.mark.parametrize("time", ["07:30\n", "0\u0667:30", "07:3\uff10"])
def test_schedule_rejects_malformed_times_on_create_and_update(app: FastAPI, time: str) -> None:
    path = "/api/zones/strip_a/schedule"
    valid = {"time": "07:30", "days": [0], "action": {"power": False}}
    created = request(app, "POST", path, json=valid).json()
    invalid = {**valid, "time": time}

    for method, url in [("POST", path), ("PUT", f"{path}/{created['id']}")]:
        response = request(app, method, url, json=invalid)
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "time"]

    assert request(app, "GET", "/api/state").json()["library"]["schedule"] == {"strip_a": [created]}


def test_websocket_sends_state_now_and_after_changes(app: FastAPI, runtime: Runtime) -> None:
    entry = {"id": "legacy", "time": "0\u0667:3\uff10\n", "days": [0], "action": {"power": False}}
    runtime.library.load({"schedule": {"strip_a": [entry]}})
    schedule = {"strip_a": [{**entry, "time": "07:30", "enabled": True}]}
    assert request(app, "GET", "/api/state").json()["library"]["schedule"] == schedule

    async def scenario() -> None:
        incoming: asyncio.Queue[Message] = asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        outgoing: asyncio.Queue[Message] = asyncio.Queue()

        async def send(message: Message) -> None:
            outgoing.put_nowait(message)

        websocket = WebSocket({"type": "websocket"}, incoming.get, send)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(ws_routes.websocket_state(websocket, runtime))
            assert (await outgoing.get())["type"] == "websocket.accept"
            first = json.loads((await outgoing.get())["text"])
            assert first.pop("type") == "state"
            assert StateResponse.model_validate(first).model_dump(exclude_unset=True) == first
            assert first["library"]["schedule"] == schedule
            assert first["zones"]["strip_a"]["power"] is False
            await runtime.controller.patch("strip_a", zone_patch(power=True))
            changed = json.loads((await outgoing.get())["text"])
            assert changed["zones"]["strip_a"]["power"] is True
            assert changed["sync"]["sequence"] == first["sync"]["sequence"] + 1
            assert changed["sync"] == runtime.panels.message()["sync"]
            incoming.put_nowait({"type": "websocket.disconnect"})

    with patch.object(
        runtime.panels,
        "unsubscribe",
        wraps=runtime.panels.unsubscribe,
    ) as unsubscribe:
        asyncio.run(scenario())
        unsubscribe.assert_called_once()


def test_scene_telemetry_keeps_http_and_websocket_consistent(
    app: FastAPI,
    runtime: Runtime,
) -> None:
    controller = runtime.controller
    zone = controller.zone("zigbee_a")
    zone.pending = True
    zone.errors.status = "previous error"
    topic = controller.adapters[zone.id].state_topic

    async def scenario() -> None:
        incoming: asyncio.Queue[Message] = asyncio.Queue()
        outgoing: asyncio.Queue[Message] = asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        websocket = WebSocket({"type": "websocket"}, incoming.get, outgoing.put)
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as http,
            asyncio.TaskGroup() as tasks,
        ):
            tasks.create_task(ws_routes.websocket_state(websocket, runtime))
            assert (await outgoing.get())["type"] == "websocket.accept"
            first = json.loads((await outgoing.get())["text"])
            assert first.pop("type") == "state"

            controller.handle_report(
                topic,
                {"state": "ON", "brightness": 254, "color": {"hue": 361}},
            )
            after_bad = await http.get("/api/state")
            assert after_bad.status_code == 200
            assert after_bad.json() == first

            controller.handle_report(topic, {"brightness": 127})
            accepted = json.loads((await outgoing.get())["text"])
            assert accepted.pop("type") == "state"
            assert accepted["sync"]["sequence"] == first["sync"]["sequence"] + 1
            reported = accepted["zones"][zone.id]
            assert (reported["power"], reported["parts"][0]["brightness"], reported["pending"]) == (
                False,
                50,
                False,
            )
            after_good = await http.get("/api/state")
            assert after_good.status_code == 200
            assert after_good.json() == accepted
            incoming.put_nowait({"type": "websocket.disconnect"})

    asyncio.run(scenario())


def test_unknown_strip_effect_rejects_whole_report(app: FastAPI, runtime: Runtime) -> None:
    controller = runtime.controller
    zone = controller.zone("strip_a")
    topic = controller.adapters[zone.id].state_topic
    controller.handle_report(topic, {"strips": {"strip_a_1": {"effect": "pulse"}}})
    assert zone.parts[0].effect == "pulse"
    zone.pending = True
    zone.errors.status = "previous error"
    zone.online = False
    before = request(app, "GET", "/api/state").json()

    controller.handle_report(
        topic,
        {"power": True, "strips": {"strip_a_1": {"brightness": 90, "effect": "strobe"}}},
    )
    assert request(app, "GET", "/api/state").json() == before

    controller.handle_report(
        topic,
        {"power": True, "strips": {"strip_a_1": {"brightness": 90, "effect": None}}},
    )
    after = request(app, "GET", "/api/state").json()
    assert after["sync"]["sequence"] == before["sync"]["sequence"] + 1
    state = SceneState.model_validate(after["zones"][zone.id])
    assert (state.power, state.parts[0].brightness, state.parts[0].effect) == (True, 90, None)
    assert (state.online, state.pending, state.error) == (True, False, None)


@pytest.mark.parametrize("blocked", [False, True])
def test_websocket_cleans_up_after_failed_send(runtime: Runtime, blocked: bool) -> None:
    events: list[str] = []

    async def receive() -> Message:
        if not events:
            return {"type": "websocket.connect"}
        await asyncio.Event().wait()
        raise AssertionError("receiver should have been cancelled")

    async def send(event: Message) -> None:
        kind = str(event["type"])
        events.append(kind)
        if kind == "websocket.send":
            if blocked:
                await asyncio.Event().wait()
            raise OSError("disconnected")

    websocket = WebSocket({"type": "websocket"}, receive, send)
    with (
        patch.object(ws_routes, "SEND_TIMEOUT_S", 0.01),
        patch.object(
            runtime.panels,
            "unsubscribe",
            wraps=runtime.panels.unsubscribe,
        ) as unsubscribe,
    ):
        asyncio.run(ws_routes.websocket_state(websocket, runtime))
        unsubscribe.assert_called_once()
    expected = ["websocket.accept", "websocket.send"]
    if blocked:
        expected.append("websocket.close")
    assert events == expected


def test_websocket_pings_a_quiet_panel_between_states(runtime: Runtime) -> None:
    async def scenario() -> None:
        incoming: asyncio.Queue[Message] = asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        outgoing: asyncio.Queue[Message] = asyncio.Queue()
        websocket = WebSocket({"type": "websocket"}, incoming.get, outgoing.put)

        async def frame() -> dict[str, object]:
            async with asyncio.timeout(1):
                message = await outgoing.get()
            assert message["type"] == "websocket.send"
            return dict(json.loads(message["text"]))

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(ws_routes.websocket_state(websocket, runtime))
            assert (await outgoing.get())["type"] == "websocket.accept"
            assert (await frame())["type"] == "state"
            assert await frame() == {"type": "ping"}
            await runtime.controller.patch("strip_a", zone_patch(power=True))
            changed = await frame()
            assert changed["type"] == "state"
            assert changed["sync"] == runtime.panels.message()["sync"]
            assert await frame() == {"type": "ping"}
            incoming.put_nowait({"type": "websocket.disconnect"})

    with patch.object(ws_routes, "HEARTBEAT_S", 0.02):
        asyncio.run(scenario())


def test_websocket_ping_never_replaces_a_waiting_state(runtime: Runtime) -> None:
    controller = runtime.controller
    sent: list[dict[str, object]] = []
    ping_started = asyncio.Event()
    release_ping = asyncio.Event()

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        if message["type"] != "websocket.send":
            return
        text = str(message["text"])
        sent.append(json.loads(text))
        if text == ws_routes.PING_FRAME and not release_ping.is_set():
            ping_started.set()
            await release_ping.wait()

    async def scenario() -> None:
        websocket = WebSocket({"type": "websocket"}, receive, send)
        await websocket.accept()
        mailbox = controller.panels.subscribe()
        sender = asyncio.create_task(ws_routes._send_states(websocket, mailbox))
        try:
            async with asyncio.timeout(1):
                await ping_started.wait()
            # Updates during a slow ping still keep only the latest snapshot.
            await controller.patch("strip_a", zone_patch(power=True))
            await controller.patch("strip_a", zone_patch(brightness=40))
            assert mailbox.qsize() == 1
            release_ping.set()
            async with asyncio.timeout(1):
                await mailbox.join()
            assert [frame["type"] for frame in sent] == ["state", "ping", "state"]
            assert sent[2] == {"type": "state", **controller.panels.message()}
        finally:
            controller.panels.unsubscribe(mailbox)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    with patch.object(ws_routes, "HEARTBEAT_S", 0.02):
        asyncio.run(scenario())


def test_failed_lamp_disable_leaves_state_and_mqtt_unchanged(
    app: FastAPI,
    runtime: Runtime,
) -> None:
    controller = runtime.controller
    zone_id = "zigbee_a"
    controller.demo = False
    controller.mqtt_connected = True
    controller.handle_report("zigbee2mqtt/bridge/state", {"state": "online"})
    before = controller.zone(zone_id).json()

    with (
        patch.object(controller.transport, "disable_lamps") as disable_lamps,
        patch("shm.core.files.os.replace", side_effect=OSError("disk unavailable")),
    ):
        response = request(app, "PATCH", f"/api/zones/{zone_id}", json={"disabled": ["zigbee_a_1"]})
        disable_lamps.assert_not_called()

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not save the scene library"}
    assert controller.zone(zone_id).json() == before
    assert controller.library.disabled == {}
    assert controller.library.pending_off == {}


def test_conf_only_patch_works_before_group_membership_is_restored(
    app: FastAPI,
    runtime: Runtime,
) -> None:
    controller = runtime.controller
    controller.demo = False
    zone = controller.zone("zigbee_b")
    lamp = zone.devices[0]
    url = f"/api/zones/{zone.id}"
    conf = {"disabled": [lamp]}

    disconnected = request(app, "PATCH", url, json=conf)
    assert (disconnected.status_code, disconnected.json()) == (
        503,
        {"detail": "MQTT broker is unavailable"},
    )
    controller.mqtt_connected = True
    bridge_offline = request(app, "PATCH", url, json=conf)
    assert (bridge_offline.status_code, bridge_offline.json()) == (
        503,
        {"detail": "Zigbee bridge is unavailable"},
    )
    controller.handle_report("zigbee2mqtt/bridge/state", {"state": "online"})
    controller.handle_report("zigbee2mqtt/bridge/devices", BRIDGE_DEVICE_LIST)
    controller.handle_report(
        "zigbee2mqtt/bridge/groups",
        [group_report("zigbee_b", zone.devices[1:])],
    )
    assert not zone.online
    rejected = request(app, "PATCH", url, json={**conf, "power": True})
    assert (rejected.status_code, rejected.json()) == (503, {"detail": "Zigbee group is not ready"})
    assert controller.library.disabled == {}

    def check_saved(zone_id: str, newly_disabled: list[str]) -> None:
        assert zone_id == zone.id
        assert runtime.library.path is not None
        saved = json.loads(runtime.library.path.read_text())
        assert saved["disabled"].get(zone.id, []) == newly_disabled
        assert saved["pending_off"].get(zone.id, []) == newly_disabled

    with (
        patch.object(controller.transport, "disable_lamps", side_effect=check_saved),
        patch.object(controller.transport, "changed") as changed,
    ):
        disabled = request(app, "PATCH", url, json=conf)
        assert disabled.status_code == 200
        assert disabled.json()["online"] is True
        changed.assert_called_once_with(zone.id)
        changed.reset_mock()

        enabled = request(app, "PATCH", url, json={"disabled": []})
        assert enabled.status_code == 200
        assert enabled.json()["disabled"] == []
        assert enabled.json()["online"] is False
        assert enabled.json()["pending"] is False
        assert enabled.json()["error"] == "Bulbs in group: 2/3"
        changed.assert_not_called()
        assert request(app, "PATCH", url, json={"power": True}).status_code == 503

        controller.handle_report(
            "zigbee2mqtt/bridge/groups",
            [group_report("zigbee_b", zone.devices)],
        )
        assert request(app, "PATCH", url, json={"power": True}).status_code == 200
        changed.assert_called_once_with(zone.id)


def test_patch_validates_mask_against_final_conf(app: FastAPI, runtime: Runtime) -> None:
    controller = runtime.controller
    zone = controller.zone("zigbee_a")
    lamp = zone.devices[0]
    url = f"/api/zones/{zone.id}"
    before = zone.json()

    invalid = request(app, "PATCH", url, json={"active": [lamp], "disabled": [lamp]})
    assert invalid.status_code == 422
    assert invalid.json() == {"detail": f"Lamp is disabled: {lamp}"}
    assert zone.json() == before
    assert controller.library.disabled == {}

    assert request(app, "PATCH", url, json={"disabled": [lamp]}).status_code == 200
    assert lamp not in zone.active
    assert request(app, "PATCH", url, json={"active": [lamp], "disabled": []}).status_code == 200
    assert zone.active == [lamp]


def test_stored_setup_in_the_data_directory_wins(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("SHM_CONFIG", str(FIXTURE))
    monkeypatch.setenv("SHM_DATA", str(tmp_path))
    monkeypatch.setenv("SHM_DEMO", "1")
    stored = parse_setup(
        {"scenes": [{"id": "only", "name": "Only", "kind": "zigbee", "lamps": []}]},
    )
    save_setup(tmp_path / SETUP_FILE, stored)
    scenes = request(create_app(), "GET", "/api/config").json()["scenes"]
    assert [scene["id"] for scene in scenes] == ["only"]
