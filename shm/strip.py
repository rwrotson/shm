"""Pure rendering and current limiting for the Raspberry Pi strip agent."""

from __future__ import annotations

import colorsys
import math
from dataclasses import asdict, dataclass


PIXEL_IDLE_MA = 1
CHANNEL_FULL_MA = 20
EFFECTS = {None, "solid", "rainbow", "pulse", "chase"}


@dataclass
class StripCommand:
    power: bool = False
    hue: float = 30.0
    saturation: float = 100.0
    brightness: float = 60.0
    effect: str | None = None
    velocity: float = 50.0

    @classmethod
    def parse(cls, payload: object) -> "StripCommand":
        if not isinstance(payload, dict):
            raise ValueError("command must be an object")
        allowed = set(cls.__dataclass_fields__)
        if set(payload) != allowed:
            raise ValueError("command must contain power, hue, saturation, brightness, effect, velocity")
        if type(payload["power"]) is not bool:
            raise ValueError("power must be boolean")
        validated = payload.copy()
        for name, maximum in (("hue", 360), ("saturation", 100), ("brightness", 100), ("velocity", 100)):
            value = payload[name]
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximum:
                raise ValueError(f"{name} must be a finite number from 0 to {maximum}")
            validated[name] = float(value)
        if payload["effect"] not in EFFECTS:
            raise ValueError("unknown effect")
        return cls(**validated)

    def json(self) -> dict:
        return asdict(self)


def rgb(hue: float, saturation: float) -> tuple[int, int, int]:
    channels = colorsys.hsv_to_rgb((hue % 360) / 360, saturation / 100, 1)
    return tuple(round(channel * 255) for channel in channels)


def render(command: StripCommand, elapsed: float, count: int, limit_ma: int | None = None) -> list[tuple[int, int, int]]:
    if not command.power:
        return [(0, 0, 0)] * count

    phase = elapsed * (0.15 + command.velocity * 0.025)
    base_brightness = command.brightness / 100
    if command.effect == "pulse":
        base_brightness *= 0.15 + 0.85 * (1 + math.sin(phase * math.tau)) / 2

    pixels: list[tuple[int, int, int]] = []
    for index in range(count):
        if command.effect == "chase":
            position = (index / count - phase / 8) % 1
            factor = base_brightness if position < 0.12 else 0
        else:
            factor = base_brightness
        hue = command.hue + (index * 360 / count + phase * 30 if command.effect == "rainbow" else 0)
        pixels.append(tuple(round(value * factor) for value in rgb(hue, command.saturation)))
    return pixels if limit_ma is None else limit_current(pixels, limit_ma)


def estimated_current_ma(pixels: list[tuple[int, int, int]]) -> float:
    return len(pixels) * PIXEL_IDLE_MA + sum(
        sum(pixel) * CHANNEL_FULL_MA / 255 for pixel in pixels
    )


def limit_current(pixels: list[tuple[int, int, int]], limit_ma: int) -> list[tuple[int, int, int]]:
    estimated = estimated_current_ma(pixels)
    if estimated <= limit_ma:
        return pixels
    idle = len(pixels) * PIXEL_IDLE_MA
    if limit_ma <= idle:
        return [(0, 0, 0)] * len(pixels)
    factor = (limit_ma - idle) / (estimated - idle)
    return [tuple(int(value * factor) for value in pixel) for pixel in pixels]
