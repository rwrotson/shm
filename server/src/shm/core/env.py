from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from shm.core.config import REPO_ROOT

DEFAULT_DATA_ROOT = REPO_ROOT / "data"


class EnvSettings(BaseModel):
    """Server settings from SHM_*, MQTT_* and TZ environment variables; every one is optional."""

    shm_config: Path | None = Field(
        default=None,
        description="Setup TOML file; config/setup.toml in the repository by default.",
    )
    shm_data: Path | None = Field(
        default=None,
        description="Explicit directory of library.json, overriding the mode-specific default.",
    )
    shm_data_root: Path | None = Field(
        default=None,
        description="Parent of shm (live) and shm-demo (demo); data in the repository by default.",
    )
    shm_demo: bool = Field(
        default=False,
        description="Mark every scene online and send nothing to MQTT.",
    )
    mqtt_host: str = Field(default="localhost", description="MQTT broker host.")
    mqtt_port: int = Field(default=1883, ge=1, le=65535, description="MQTT broker port.")
    mqtt_username: str | None = Field(
        default=None,
        description="MQTT user, if the broker needs one.",
    )
    mqtt_password: str | None = Field(default=None, description="MQTT password of that user.")
    tz: str | None = Field(
        default=None,
        description="IANA time zone of the TIME schedule; the server's local time by default.",
    )

    @property
    def data_directory(self) -> Path:
        """Resolve the library directory using the effective mode and overrides."""
        root = self.shm_data_root or DEFAULT_DATA_ROOT
        return self.shm_data or root / ("shm-demo" if self.shm_demo else "shm")


class _EnvironmentSettings(BaseSettings, EnvSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True)


def load_env_settings() -> EnvSettings:
    """Read the settings from the environment; the only place that reads these variables."""
    return EnvSettings.model_validate(_EnvironmentSettings().model_dump())
