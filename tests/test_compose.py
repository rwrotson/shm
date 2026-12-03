"""Check the Compose port bindings and API storage without starting containers."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs the Docker CLI")


def render_config(
    bind_ip: str | None,
    *,
    demo: str = "1",
    data: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("LAN_BIND_IP", None)
    if bind_ip is not None:
        env["LAN_BIND_IP"] = bind_ip
    env.pop("SHM_DATA", None)
    if data is not None:
        env["SHM_DATA"] = data
    env["SHM_DEMO"] = demo
    env["ZIGBEE_SERIAL_PORT"] = "/dev/null"

    return subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "-f",
            "compose.yaml",
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=15,
    )


def services(
    bind_ip: str = "127.0.0.1",
    *,
    demo: str = "1",
    data: str | None = None,
) -> dict[str, Any]:
    result = render_config(bind_ip, demo=demo, data=data)
    assert result.returncode == 0, result.stderr
    rendered: dict[str, Any] = json.loads(result.stdout)["services"]
    return rendered


@pytest.mark.parametrize("bind_ip", [None, ""])
def test_requires_bind_ip_when_missing_or_empty(bind_ip: str | None) -> None:
    result = render_config(bind_ip)
    assert result.returncode != 0
    assert "Set LAN_BIND_IP" in result.stderr


def test_publishes_only_the_panel_on_the_lan() -> None:
    published_ports = {
        service: [(port["host_ip"], port["published"], port["target"]) for port in ports]
        for service, config in services("192.168.1.15").items()
        if (ports := config.get("ports"))
    }
    assert published_ports == {
        "mosquitto": [("127.0.0.1", "1883", 1883)],
        "zigbee2mqtt": [("127.0.0.1", "8080", 8080)],
        "web": [("192.168.1.15", "8088", 80)],
    }


@pytest.mark.parametrize("demo", ["0", "1"])
def test_api_uses_separate_live_and_demo_binds(demo: str) -> None:
    api = services(demo=demo)["api"]
    assert api["environment"]["SHM_DEMO"] == demo
    assert api["environment"]["SHM_DATA_ROOT"] == "/app/data"
    assert api["environment"]["SHM_DATA"] == ""
    data_binds = {
        volume["target"]: (volume["type"], Path(volume["source"]))
        for volume in api["volumes"]
        if volume["target"].startswith("/app/data")
    }
    assert data_binds == {
        "/app/data/shm": ("bind", ROOT / "data" / "shm"),
        "/app/data/shm-demo": ("bind", ROOT / "data" / "shm-demo"),
    }


def test_mqtt_clients_wait_for_a_healthy_broker() -> None:
    rendered = services()
    assert "mosquitto_sub" in rendered["mosquitto"]["healthcheck"]["test"]
    for service in ("zigbee2mqtt", "api"):
        assert rendered[service]["depends_on"]["mosquitto"]["condition"] == "service_healthy", (
            service
        )
    # nginx re-resolves the API, so the panel starts without waiting for its health.
    assert rendered["web"]["depends_on"]["api"]["condition"] == "service_started"


def test_api_passes_through_an_explicit_data_directory() -> None:
    api = services(data="/tmp/fixture-library")["api"]
    assert api["environment"]["SHM_DATA"] == "/tmp/fixture-library"
