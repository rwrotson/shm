# The only place that reads the agent's environment variables.

import os
from dataclasses import dataclass
from pathlib import Path

# config/setup.toml of the repository checkout.
DEFAULT_CONFIG = Path(__file__).resolve().parents[3] / "config" / "setup.toml"


@dataclass(frozen=True)
class Env:
    """Agent settings from SHM_CONFIG and MQTT_* environment variables."""

    shm_config: str | None = None
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str | None = None
    mqtt_password: str | None = None


def load_env(environ: dict[str, str] | None = None) -> Env:
    """Read the settings; empty variables count as unset."""
    source = os.environ if environ is None else environ

    def get(name: str) -> str | None:
        return source.get(name) or None

    return Env(
        shm_config=get("SHM_CONFIG"),
        mqtt_host=get("MQTT_HOST") or "localhost",
        mqtt_port=int(get("MQTT_PORT") or 1883),
        mqtt_username=get("MQTT_USERNAME"),
        mqtt_password=get("MQTT_PASSWORD"),
    )
