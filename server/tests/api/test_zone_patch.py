import pytest


pytest.importorskip("pydantic")
pytest.importorskip("paho.mqtt.client")
pytest.importorskip("fastapi")

from pydantic import ValidationError

from shm.api import ZonePatch


def test_zone_patch_accepts_floats_and_legacy_integers() -> None:
    patch = ZonePatch.model_validate({"hue": 181.125, "brightness": 50, "velocity": 62.5})
    assert patch.hue == 181.125
    assert patch.brightness == 50.0
    assert patch.velocity == 62.5


@pytest.mark.parametrize("bad", [True, "50.5", float("nan"), float("inf"), float("-inf"), 100.01])
def test_zone_patch_rejects_invalid_numeric_values(bad: object) -> None:
    with pytest.raises(ValidationError):
        ZonePatch.model_validate({"brightness": bad})


def test_old_speed_field_is_not_part_of_api() -> None:
    with pytest.raises(ValidationError):
        ZonePatch.model_validate({"speed": 50})
