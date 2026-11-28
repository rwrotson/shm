"""Run on Raspberry Pi 3 B+ beside a strip scene's LEDs: `python -m shm.pi_agent --scene <id>`."""

from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from typing import Protocol

import paho.mqtt.client as mqtt

from shm.config import Scene, load_setup
from shm.domain import StripAdapter
from shm.strip import StripCommand, render

log = logging.getLogger(__name__)


class Pixels(Protocol):
    def show(self, pixels: list[tuple[int, int, int]]) -> None: ...


class DryRunPixels:
    def show(self, _pixels: list[tuple[int, int, int]]) -> None:
        pass


class PiPixels:
    def __init__(self, count: int) -> None:
        from rpi_ws281x import Color, PixelStrip, ws

        self._color = Color
        self._strip = PixelStrip(
            count, 18, freq_hz=800_000, dma=10, invert=False,
            brightness=255, channel=0, strip_type=ws.WS2811_STRIP_GRB,
        )
        self._strip.begin()

    def show(self, pixels: list[tuple[int, int, int]]) -> None:
        for index, (red, green, blue) in enumerate(pixels):
            self._strip.setPixelColor(index, self._color(red, green, blue))
        self._strip.show()


class PiAgent:
    def __init__(self, scene: Scene, pixels: Pixels) -> None:
        adapter = StripAdapter(scene.topic)
        self.set_topic = adapter.topic
        self.state_topic = adapter.state_topic
        self.count = scene.leds
        self.limit_ma = scene.current_limit_ma
        self.pixels = pixels
        self.command = StripCommand()
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.mqtt = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"shm-pi-{scene.id}")
        username = os.getenv("MQTT_USERNAME")
        if username:
            self.mqtt.username_pw_set(username, os.getenv("MQTT_PASSWORD"))
        self.mqtt.will_set(self.state_topic, json.dumps({"online": False}), qos=1, retain=True)
        self.mqtt.on_connect = self._on_connect
        self.mqtt.on_message = self._on_message

    def _on_connect(self, client: mqtt.Client, _userdata: object, _flags: object, reason: object, _properties: object) -> None:
        if reason.is_failure:
            log.error("MQTT connection refused: %s", reason)
            return
        client.subscribe(self.set_topic)
        self.report()

    def _on_message(self, _client: mqtt.Client, _userdata: object, message: mqtt.MQTTMessage) -> None:
        try:
            command = StripCommand.parse(json.loads(message.payload))
        except (ValueError, UnicodeDecodeError) as exc:
            self.report(error=str(exc))
            return
        with self.lock:
            self.command = command
            self.started = time.monotonic()
        self.report()

    def report(self, error: str | None = None) -> None:
        with self.lock:
            state = self.command.json()
        state["online"] = True
        if error:
            state["error"] = error
        self.mqtt.publish(self.state_topic, json.dumps(state), qos=1, retain=True)

    def run(self) -> None:
        self.mqtt.connect_async(os.getenv("MQTT_HOST", "localhost"), int(os.getenv("MQTT_PORT", "1883")))
        self.mqtt.loop_start()
        try:
            while True:
                with self.lock:
                    command = self.command
                    elapsed = time.monotonic() - self.started
                self.pixels.show(render(command, elapsed, self.count, self.limit_ma))
                time.sleep(1 / 25)
        except KeyboardInterrupt:
            pass
        finally:
            self.pixels.show([(0, 0, 0)] * self.count)
            self.mqtt.publish(self.state_topic, json.dumps({"online": False}), qos=1, retain=True)
            self.mqtt.disconnect()
            self.mqtt.loop_stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="SHM Raspberry Pi LED agent")
    parser.add_argument("--scene", required=True, help="strip scene id from the setup config")
    parser.add_argument("--config", help="setup config (default: SHM_CONFIG or config/setup.toml)")
    parser.add_argument("--dry-run", action="store_true", help="render without GPIO")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        scene = load_setup(args.config).scene(args.scene)
    except KeyError:
        parser.error(f"unknown scene {args.scene!r}")
    if scene.kind != "strip":
        parser.error(f"scene {args.scene!r} is not a strip scene")
    PiAgent(scene, DryRunPixels() if args.dry_run else PiPixels(scene.leds)).run()


if __name__ == "__main__":
    main()
