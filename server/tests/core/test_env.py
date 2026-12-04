from pathlib import Path

import pytest

from shm.core.config import DEFAULT_PATH, REPO_ROOT
from shm.core.env import DEFAULT_DATA_ROOT, EnvSettings, load_env_settings


def test_defaults_without_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in EnvSettings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    assert load_env_settings() == EnvSettings()


def test_environment_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHM_CONFIG", "/x/setup.toml")
    monkeypatch.setenv("SHM_DATA_ROOT", "/x/data")
    monkeypatch.setenv("SHM_DEMO", "1")
    monkeypatch.setenv("MQTT_PORT", "1884")
    monkeypatch.setenv("MQTT_USERNAME", "")
    monkeypatch.setenv("TZ", "Europe/Berlin")
    env = load_env_settings()
    assert env.shm_config == Path("/x/setup.toml")
    assert env.data_directory == Path("/x/data/shm-demo")
    assert env.shm_demo is True
    assert env.mqtt_port == 1884
    assert env.mqtt_username is None
    assert env.tz == "Europe/Berlin"


def test_repository_data_defaults() -> None:
    assert DEFAULT_DATA_ROOT == REPO_ROOT / "data"
    assert DEFAULT_PATH.is_file()
    assert EnvSettings().data_directory == DEFAULT_DATA_ROOT / "shm"
    assert EnvSettings(shm_demo=True).data_directory == DEFAULT_DATA_ROOT / "shm-demo"


@pytest.mark.parametrize("mode", ["0", "1"])
def test_explicit_data_overrides_root(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("SHM_DEMO", mode)
    monkeypatch.setenv("SHM_DATA_ROOT", "/x/data")
    monkeypatch.setenv("SHM_DATA", "/x/fixture")
    assert load_env_settings().data_directory == Path("/x/fixture")


def test_every_setting_is_described() -> None:
    assert all(field.description for field in EnvSettings.model_fields.values())
