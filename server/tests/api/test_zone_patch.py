import pytest
from pydantic import ValidationError

from shm.devices.zones import ZonePatch


def test_zone_patch_accepts_floats_and_legacy_integers() -> None:
    patch = ZonePatch.model_validate(
        {"parts": {"1": {"hue": 181.125, "brightness": 50, "velocity": 62.5}}},
    )
    assert patch.model_dump(exclude_unset=True) == {
        "parts": {"1": {"hue": 181.125, "brightness": 50.0, "velocity": 62.5}},
    }


def test_zone_patch_keeps_an_explicit_null_effect() -> None:
    patch = ZonePatch.model_validate({"parts": {"2": {"effect": None}}})
    assert patch.model_dump(exclude_unset=True) == {"parts": {"2": {"effect": None}}}


@pytest.mark.parametrize("bad", [True, "50.5", float("nan"), float("inf"), float("-inf"), 100.01])
def test_zone_patch_rejects_invalid_numeric_values(bad: object) -> None:
    with pytest.raises(ValidationError):
        ZonePatch.model_validate({"parts": {"1": {"brightness": bad}}})


@pytest.mark.parametrize(
    "body",
    [
        {"speed": 50},
        {"brightness": 50},
        {"parts": {"1": {"speed": 50}}},
        {"parts": {"1": {"hue": None}}},
        {"parts": []},
    ],
)
def test_old_and_flat_fields_are_not_part_of_api(body: object) -> None:
    with pytest.raises(ValidationError):
        ZonePatch.model_validate(body)
