# Run on Raspberry Pi 3 B+ beside a strip scene's LEDs: `python -m app.pi_agent --scene <id>`.
# Temporary home until the separate pi/ package; it is outside the layer contract and coverage.

import argparse
import json
import logging
import threading
import time
from typing import Protocol

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from app.core.config import Scene, load_setup
from app.core.env import EnvSettings, load_env_settings
from app.devices.adapters import StripAdapter
from app.devices.strip import Pixel, StripCommand, render

log = logging.getLogger(__name__)


class Pixels(Protocol):
    """An LED output."""

    def show(self, pixels: list[Pixel]) -> None:
        """Show one frame."""
        ...


class DryRunPixels:
    """An output that shows nothing."""

    def show(self, pixels: list[Pixel]) -> None:
        """Drop the frame."""


class PiPixels:
    """The strip on the Pi's GPIO 18."""

    def __init__(self, count: int) -> None:
        # Only installed on the Pi, without type information.
        from rpi_ws281x import Color, PixelStrip, ws  # type: ignore[import-not-found]  # noqa: PLC0415

        self._color = Color
        self._strip = PixelStrip(
            count,
            18,
            freq_hz=800_000,
            dma=10,
            invert=False,
            brightness=255,
            channel=0,
            strip_type=ws.WS2811_STRIP_GRB,
        )
        self._strip.begin()

    def show(self, pixels: list[Pixel]) -> None:
        """Send one frame to the strip."""
        for index, (red, green, blue) in enumerate(pixels):
            self._strip.setPixelColor(index, self._color(red, green, blue))
        self._strip.show()


class PiAgent:
    """Render a strip scene's MQTT commands and report its state."""

    def __init__(self, scene: Scene, pixels: Pixels, env: EnvSettings) -> None:
        adapter = StripAdapter(scene.topic)
        self.set_topic = adapter.topic
        self.state_topic = adapter.state_topic
        self.count = scene.leds
        self.limit_ma = scene.current_limit_ma
        self.pixels = pixels
        self.command = StripCommand()
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.mqtt = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=f"shm-pi-{scene.id}")
        self.env = env
        if env.mqtt_username:
            self.mqtt.username_pw_set(env.mqtt_username, env.mqtt_password)
        self.mqtt.will_set(self.state_topic, json.dumps({"online": False}), qos=1, retain=True)
        self.mqtt.on_connect = self._on_connect
        self.mqtt.on_message = self._on_message

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason.is_failure:
            log.error("MQTT connection refused: %s", reason)
            return
        client.subscribe(self.set_topic)
        self.report()

    def _on_message(
        self,
        _client: mqtt.Client,
        _userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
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
        """Publish the current command as the retained scene state."""
        with self.lock:
            state = self.command.json()
        state["online"] = True
        if error:
            state["error"] = error
        self.mqtt.publish(self.state_topic, json.dumps(state), qos=1, retain=True)

    def run(self) -> None:
        """Render at 25 frames per second until interrupted, then blank the strip."""
        self.mqtt.connect_async(self.env.mqtt_host, self.env.mqtt_port)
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
    """Start the agent for one strip scene of the setup."""
    parser = argparse.ArgumentParser(description="SHM Raspberry Pi LED agent")
    parser.add_argument("--scene", required=True, help="strip scene id from the setup config")
    parser.add_argument("--config", help="setup config (default: SHM_CONFIG or config/setup.toml)")
    parser.add_argument("--dry-run", action="store_true", help="render without GPIO")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    env = load_env_settings()
    try:
        scene = load_setup(args.config or env.shm_config).scene(args.scene)
    except KeyError:
        parser.error(f"unknown scene {args.scene!r}")
    if scene.kind != "strip":
        parser.error(f"scene {args.scene!r} is not a strip scene")
    PiAgent(scene, DryRunPixels() if args.dry_run else PiPixels(scene.leds), env).run()


if __name__ == "__main__":
    main()
