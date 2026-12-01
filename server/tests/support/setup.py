from pathlib import Path

from shm.core.config import load_setup
from shm.devices.adapters import build_adapters

# An abstract test setup, independent of config/setup.toml: strip_a, strip_b, zigbee_a (group_a,
# 5 lamps), zigbee_b and zigbee_c (3 lamps each).
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "setup.toml"
SETUP = load_setup(FIXTURE)
ADAPTERS = build_adapters(SETUP)
