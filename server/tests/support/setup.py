from pathlib import Path

from shm.core.config import load_setup
from shm.devices.adapters import build_adapters

# An abstract test setup, independent of config/setup.toml: strip_a, strip_b, zigbee_a (group_a,
# 5 lamps), zigbee_b and zigbee_c (3 lamps each).
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "setup.toml"
SETUP = load_setup(FIXTURE)
ADAPTERS = build_adapters(SETUP)

IEEE_ADDRESSES = {
    lamp: f"0x{index:016x}"
    for index, lamp in enumerate(
        lamp for scene in SETUP.scenes if scene.kind == "zigbee" for lamp in scene.devices
    )
}
BRIDGE_DEVICE_LIST = [
    {"ieee_address": address, "friendly_name": lamp} for lamp, address in IEEE_ADDRESSES.items()
]


def group_report(name: str, lamps: list[str]) -> dict[str, object]:
    return {
        "friendly_name": name,
        "members": [{"ieee_address": IEEE_ADDRESSES[lamp], "endpoint": 1} for lamp in lamps],
    }
