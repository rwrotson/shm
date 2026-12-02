# Reference rendering and current limiting for the panel's PSU estimate.

import colorsys
import math
from dataclasses import asdict, dataclass
from typing import Any, Self

from pydantic import TypeAdapter, ValidationError

from shm.core.effects import Effect

type Pixel = tuple[int, int, int]

PIXEL_IDLE_MA = 1
CHANNEL_FULL_MA = 20
# The lit share of the strip in the chase effect.
CHASE_WIDTH = 0.12
_EFFECT = TypeAdapter(Effect)


@dataclass
class StripCommand:
    """The command to render for a strip scene."""

    power: bool = False
    hue: float = 30.0
    saturation: float = 100.0
    brightness: float = 60.0
    effect: Effect = None
    velocity: float = 50.0

    @classmethod
    def parse(cls, payload: object) -> Self:
        """Validate an MQTT command; old commands with `speed` are rejected."""
        if not isinstance(payload, dict):
            raise ValueError("command must be an object")
        allowed = set(cls.__dataclass_fields__)
        if set(payload) != allowed:
            raise ValueError(
                "command must contain power, hue, saturation, brightness, effect, velocity",
            )
        if type(payload["power"]) is not bool:
            raise ValueError("power must be boolean")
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
                raise ValueError(f"{name} must be a finite number from 0 to {maximum}")
            validated[name] = float(value)
        try:
            validated["effect"] = _EFFECT.validate_python(payload["effect"], strict=True)
        except ValidationError as error:
            raise ValueError("unknown effect") from error
        return cls(**validated)

    def json(self) -> dict[str, Any]:
        """Return the command as sent over MQTT."""
        return asdict(self)


def rgb(hue: float, saturation: float) -> Pixel:
    """Return the full-brightness color of a hue (degrees) and saturation (percent)."""
    red, green, blue = colorsys.hsv_to_rgb((hue % 360) / 360, saturation / 100, 1)
    return round(red * 255), round(green * 255), round(blue * 255)


def render(
    command: StripCommand,
    elapsed: float,
    count: int,
    limit_ma: int | None = None,
) -> list[Pixel]:
    """Render the frame `elapsed` seconds after the command arrived, within the current limit."""
    if not command.power:
        return [(0, 0, 0)] * count

    phase = elapsed * (0.15 + command.velocity * 0.025)
    base_brightness = command.brightness / 100
    if command.effect == "pulse":
        base_brightness *= 0.15 + 0.85 * (1 + math.sin(phase * math.tau)) / 2

    pixels: list[Pixel] = []
    for index in range(count):
        if command.effect == "chase":
            position = (index / count - phase / 8) % 1
            factor = base_brightness if position < CHASE_WIDTH else 0
        else:
            factor = base_brightness
        hue = command.hue + (index * 360 / count + phase * 30 if command.effect == "rainbow" else 0)
        red, green, blue = rgb(hue, command.saturation)
        pixels.append((round(red * factor), round(green * factor), round(blue * factor)))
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
