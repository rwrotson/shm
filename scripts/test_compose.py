"""Check the Compose port bindings and API storage without starting containers."""

import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ComposeConfigTests(unittest.TestCase):
    def render_config(
        self,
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

    def test_requires_bind_ip_when_missing_or_empty(self) -> None:
        for bind_ip in (None, ""):
            with self.subTest(bind_ip=bind_ip):
                result = self.render_config(bind_ip)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Set LAN_BIND_IP", result.stderr)

    def test_publishes_only_the_panel_on_the_lan(self) -> None:
        result = self.render_config("192.168.1.15")
        self.assertEqual(result.returncode, 0, result.stderr)
        services = json.loads(result.stdout)["services"]
        published_ports = {
            service: [(port["host_ip"], port["published"], port["target"]) for port in ports]
            for service, config in services.items()
            if (ports := config.get("ports"))
        }
        self.assertEqual(
            published_ports,
            {
                "mosquitto": [("127.0.0.1", "1883", 1883)],
                "zigbee2mqtt": [("127.0.0.1", "8080", 8080)],
                "web": [("192.168.1.15", "8088", 80)],
            },
        )

    def test_api_uses_separate_live_and_demo_binds(self) -> None:
        for demo in ("0", "1"):
            with self.subTest(demo=demo):
                result = self.render_config("127.0.0.1", demo=demo)
                self.assertEqual(result.returncode, 0, result.stderr)
                api = json.loads(result.stdout)["services"]["api"]
                self.assertEqual(api["environment"]["SHM_DEMO"], demo)
                self.assertEqual(api["environment"]["SHM_DATA_ROOT"], "/app/data")
                self.assertEqual(api["environment"]["SHM_DATA"], "")
                self.assertEqual(
                    {
                        volume["target"]: (volume["type"], Path(volume["source"]))
                        for volume in api["volumes"]
                        if volume["target"].startswith("/app/data")
                    },
                    {
                        "/app/data/shm": ("bind", ROOT / "data" / "shm"),
                        "/app/data/shm-demo": ("bind", ROOT / "data" / "shm-demo"),
                    },
                )

    def test_every_service_rotates_json_file_logs(self) -> None:
        result = self.render_config("127.0.0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        services = json.loads(result.stdout)["services"]
        self.assertEqual(set(services), {"mosquitto", "zigbee2mqtt", "api", "web"})
        for service, config in services.items():
            with self.subTest(service=service):
                self.assertEqual(
                    config.get("logging"),
                    {
                        "driver": "json-file",
                        "options": {"max-size": "10m", "max-file": "3"},
                    },
                )

    def test_mqtt_clients_wait_for_a_healthy_broker(self) -> None:
        result = self.render_config("127.0.0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        services = json.loads(result.stdout)["services"]
        self.assertIn("mosquitto_sub", services["mosquitto"]["healthcheck"]["test"])
        for service in ("zigbee2mqtt", "api"):
            with self.subTest(service=service):
                self.assertEqual(
                    services[service]["depends_on"]["mosquitto"]["condition"],
                    "service_healthy",
                )
        # nginx re-resolves the API, so the panel starts without waiting for its health.
        self.assertEqual(services["web"]["depends_on"]["api"]["condition"], "service_started")

    def test_api_passes_through_an_explicit_data_directory(self) -> None:
        result = self.render_config("127.0.0.1", data="/tmp/fixture-library")
        self.assertEqual(result.returncode, 0, result.stderr)
        api = json.loads(result.stdout)["services"]["api"]
        self.assertEqual(api["environment"]["SHM_DATA"], "/tmp/fixture-library")
