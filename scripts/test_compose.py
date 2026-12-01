"""Check the Compose port bindings without starting containers."""

import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ComposePortTests(unittest.TestCase):
    def render_config(self, bind_ip: str | None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop("LAN_BIND_IP", None)
        if bind_ip is not None:
            env["LAN_BIND_IP"] = bind_ip
        env["SHM_DEMO"] = "1"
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

    def test_publishes_all_three_ports_on_loopback(self) -> None:
        result = self.render_config("127.0.0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        services = json.loads(result.stdout)["services"]
        published_ports = {
            service: [
                (port["host_ip"], port["published"], port["target"]) for port in ports
            ]
            for service, config in services.items()
            if (ports := config.get("ports"))
        }
        self.assertEqual(
            published_ports,
            {
                "mosquitto": [("127.0.0.1", "1883", 1883)],
                "zigbee2mqtt": [("127.0.0.1", "8080", 8080)],
                "web": [("127.0.0.1", "8088", 80)],
            },
        )
