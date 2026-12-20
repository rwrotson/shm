"""Build the API and web images and check that nginx follows the API to a new address.

nginx re-resolves the API (`resolve` in client/nginx.conf), so recreating the API container at
another IP must not need a restart of the web container. Runs only with SHM_SMOKE=1: it builds
both images and starts a separate Compose project, which takes minutes and a local Docker daemon.
"""

import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
SUBNET_PREFIX = os.environ.get("SMOKE_SUBNET_PREFIX", "172.30.250")
PROXY_DEADLINE = 30.0

pytestmark = pytest.mark.skipif(os.environ.get("SHM_SMOKE") != "1", reason="set SHM_SMOKE=1")

# Smoke builds use the release build network, independent of the home host DNS setup.
OVERRIDE = """\
services:
  mosquitto:
    ports: !reset []
  api:
    build:
      network: default
    volumes: !override
      - ./server/tests/fixtures/setup.toml:/app/config/setup.toml:ro
    tmpfs:
      - /app/data/shm-demo
    networks:
      default:
        ipv4_address: ${SMOKE_API_IP}
  web:
    build:
      network: default
    ports: !override
      - "127.0.0.1::80"
networks:
  default:
    ipam:
      config:
        - subnet: ${SMOKE_SUBNET_PREFIX}.0/24
"""

Compose = Callable[..., str]


@pytest.fixture(scope="module")
def compose(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Compose]:
    override = tmp_path_factory.mktemp("smoke") / "compose.yaml"
    override.write_text(OVERRIDE)
    project = f"shm-smoke-{secrets.token_hex(4)}"
    env = os.environ | {
        "LAN_BIND_IP": "127.0.0.1",
        "ZIGBEE_SERIAL_PORT": "/dev/null",
        "SHM_DEMO": "1",
        "SHM_DATA": "",
        "SHM_CONFIG": "/app/config/setup.toml",
        "TZ": "UTC",
        "SMOKE_SUBNET_PREFIX": SUBNET_PREFIX,
        "SMOKE_API_IP": f"{SUBNET_PREFIX}.10",
    }

    def run(*args: str, api_ip: str | None = None, capture: bool = True) -> str:
        if api_ip is not None:
            env["SMOKE_API_IP"] = api_ip
        command = ["docker", "compose", "--env-file", "/dev/null", "-p", project]
        command += ["-f", "compose.yaml", "-f", str(override), *args]
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=capture,
            text=True,
        )
        return result.stdout or ""

    failed_before = request.session.testsfailed
    failed = True
    try:
        run("config", "--quiet")
        run("build", "--pull", "api", "web", capture=False)
        run("up", "-d", "mosquitto", "api", "web")
        yield run
        failed = request.session.testsfailed > failed_before
    finally:
        if failed:
            run("logs", "--tail", "50", "mosquitto", "api", "web", capture=False)
        run("down", "--volumes")


def inspect(compose: Compose, service: str, template: str) -> str:
    container = compose("ps", "-q", service).strip()
    return subprocess.run(
        ["docker", "inspect", "--format", template, container],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def api_ip(compose: Compose) -> str:
    return inspect(compose, "api", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}")


def web_start(compose: Compose) -> str:
    return inspect(compose, "web", "{{.Id}} {{.State.StartedAt}} {{.RestartCount}}")


def get(opener: urllib.request.OpenerDirector, url: str) -> bytes:
    try:
        response = opener.open(url, timeout=2)
    except urllib.error.HTTPError as error:
        error.close()  # nginx answers 502/504 while the API starts; retried by check_proxy
        raise AssertionError(f"HTTP {error.code} on {url}") from None
    with response:
        assert response.status == HTTPStatus.OK, f"HTTP {response.status} on {url}"
        body: bytes = response.read()
        return body


def websocket_instance(address: str) -> str:
    with connect(f"ws://{address}/api/ws", open_timeout=2, proxy=None) as socket:
        frame: dict[str, Any] = json.loads(socket.recv(timeout=2))
    assert frame["type"] == "state"
    instance: str = frame["sync"]["instance_id"]
    return instance


def check_proxy(address: str, previous: str | None = None) -> str:
    """Return the API instance once nginx serves the panel and matching HTTP and WebSocket state."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + PROXY_DEADLINE
    while True:
        try:
            get(opener, f"http://{address}/")
            instance = json.loads(get(opener, f"http://{address}/api/state"))["sync"]["instance_id"]
            assert isinstance(instance, str), "HTTP state is missing the instance ID"
            assert instance, "HTTP state is missing the instance ID"
            assert instance != previous, "nginx still serves the previous API instance"
            assert websocket_instance(address) == instance, (
                "HTTP and WebSocket API instances differ"
            )
        except AssertionError, OSError, KeyError, ValueError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
        else:
            return instance


@pytest.mark.timeout(900)
def test_nginx_follows_the_api_to_a_new_address(compose: Compose) -> None:
    compose("exec", "-T", "web", "nginx", "-t")
    address = compose("port", "web", "80").strip()
    web = web_start(compose)
    assert api_ip(compose) == f"{SUBNET_PREFIX}.10"
    instance = check_proxy(address)

    replacement = f"{SUBNET_PREFIX}.11"
    compose("up", "-d", "--no-deps", "--force-recreate", "api", api_ip=replacement)
    assert api_ip(compose) == replacement
    check_proxy(address, previous=instance)
    assert web_start(compose) == web, "nginx container was restarted"
