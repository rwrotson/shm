from pathlib import Path

import pytest
from fastapi import FastAPI

from shm.core.env import EnvSettings
from shm.main import create_app
from shm.runtime import Runtime
from shm.services.library import Library
from tests.support.mqtt import live  # noqa: F401  (fixture registration)
from tests.support.setup import SETUP


@pytest.fixture
def runtime(tmp_path: Path) -> Runtime:
    """A demo-mode runtime on the fixture setup, with its library in a temporary folder."""
    env = EnvSettings(shm_demo=True, shm_data=tmp_path)
    return Runtime(env, SETUP, Library.open(SETUP, tmp_path))


@pytest.fixture
def app(runtime: Runtime) -> FastAPI:
    """The application around the runtime fixture; requests run without the lifespan."""
    return create_app(runtime)
