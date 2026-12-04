# Reference rendering and current limiting for the panel's PSU estimate.

import colorsys
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Self

from pydantic import TypeAdapter, ValidationError

from shm.core.effects import Effect
from shm.devices.zones import (
    DEFAULT_BRIGHTNESS,
    DEFAULT_HUE,
    DEFAULT_SATURATION,
    DEFAULT_VELOCITY,
)

type Pixel = tuple[int, int, int]

PIXEL_IDLE_MA = 1
CHANNEL_FULL_MA = 20
# The lit share of the strip in the chase effect.
CHASE_WIDTH = 0.12
_EFFECT = TypeAdapter(Effect)


@dataclass
class StripValues:
    """One strip's values in a strip scene command: those of its part."""

    hue: float = DEFAULT_HUE
    saturation: float = DEFAULT_SATURATION
    brightness: float = DEFAULT_BRIGHTNESS
    effect: Effect = None
    velocity: float = DEFAULT_VELOCITY

    @classmethod
    def parse(cls, payload: object, where: str) -> Self:
        """Validate one strip's values; old values with `speed` are rejected."""
        if not isinstance(payload, dict):
            raise ValueError(f"{where} must be an object")
        if set(payload) != set(cls.__dataclass_fields__):
            raise ValueError(
                f"{where} must contain hue, saturation, brightness, effect, velocity",
            )
        validated = payload.copy()
        for name, maximum in (
            ("hue", 360),
            ("saturation", 100),
            ("brightness", 100),
            ("velocity", 100),
        ):
            value = payload[name]
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not 0 <= value <= maximum
            ):
                raise ValueError(f"{where}.{name} must be a finite number from 0 to {maximum}")
            validated[name] = float(value)
        try:
            validated["effect"] = _EFFECT.validate_python(payload["effect"], strict=True)
        except ValidationError as error:
            raise ValueError(f"{where}: unknown effect") from error
        return cls(**validated)


@dataclass
class StripCommand:
    """The command to render for a strip scene: power and each strip's values by strip id."""

    power: bool = False
    strips: dict[str, StripValues] = field(default_factory=dict)

    @classmethod
    def parse(cls, payload: object) -> Self:
        """Validate an MQTT command (`{"power": bool, "strips": {id: values}}`)."""
        if not isinstance(payload, dict):
            raise ValueError("command must be an object")
        if set(payload) != {"power", "strips"}:
            raise ValueError("command must contain power, strips")
        if type(payload["power"]) is not bool:
            raise ValueError("power must be boolean")
        strips = payload["strips"]
        if not isinstance(strips, dict) or not all(isinstance(key, str) for key in strips):
            raise ValueError("strips must be an object")
        return cls(
            payload["power"],
            {key: StripValues.parse(value, f"strips.{key}") for key, value in strips.items()},
        )

    def json(self) -> dict[str, Any]:
        """Return the command as sent over MQTT."""
        return asdict(self)


def rgb(hue: float, saturation: float) -> Pixel:
    """Return the full-brightness color of a hue (degrees) and saturation (percent)."""
    red, green, blue = colorsys.hsv_to_rgb((hue % 360) / 360, saturation / 100, 1)
    return round(red * 255), round(green * 255), round(blue * 255)


def render_strip(power: bool, values: StripValues, elapsed: float, count: int) -> list[Pixel]:
    """Render one strip's frame `elapsed` seconds after the command arrived."""
    if not power:
        return [(0, 0, 0)] * count

    phase = elapsed * (0.15 + values.velocity * 0.025)
    base_brightness = values.brightness / 100
    if values.effect == "pulse":
        base_brightness *= 0.15 + 0.85 * (1 + math.sin(phase * math.tau)) / 2

    pixels: list[Pixel] = []
    for index in range(count):
        if values.effect == "chase":
            position = (index / count - phase / 8) % 1
            factor = base_brightness if position < CHASE_WIDTH else 0
        else:
            factor = base_brightness
        hue = values.hue + (index * 360 / count + phase * 30 if values.effect == "rainbow" else 0)
        red, green, blue = rgb(hue, values.saturation)
        pixels.append((round(red * factor), round(green * factor), round(blue * factor)))
    return pixels


def render(
    command: StripCommand,
    elapsed: float,
    counts: Mapping[str, int],
    limit_ma: int | None = None,
) -> list[Pixel]:
    """Render the scene's frame (its strips in `counts` order, each with its own values).

    The current limit applies to the whole scene; a strip missing from the command stays dark.
    """
    pixels = [
        pixel
        for strip_id, count in counts.items()
        for pixel in (
            render_strip(command.power, command.strips[strip_id], elapsed, count)
            if strip_id in command.strips
            else [(0, 0, 0)] * count
        )
    ]
    return pixels if limit_ma is None else limit_current(pixels, limit_ma)


def estimated_current_ma(pixels: list[Pixel]) -> float:
    """Estimate the strip current of a frame."""
    return len(pixels) * PIXEL_IDLE_MA + sum(sum(pixel) * CHANNEL_FULL_MA / 255 for pixel in pixels)


def limit_current(pixels: list[Pixel], limit_ma: int) -> list[Pixel]:
    """Dim a frame so its estimated current stays within the limit."""
    estimated = estimated_current_ma(pixels)
    if estimated <= limit_ma:
        return pixels
    idle = len(pixels) * PIXEL_IDLE_MA
    if limit_ma <= idle:
        return [(0, 0, 0)] * len(pixels)
    factor = (limit_ma - idle) / (estimated - idle)
    return [
        (int(red * factor), int(green * factor), int(blue * factor)) for red, green, blue in pixels
    ]
