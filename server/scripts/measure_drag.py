"""Measure how a brightness fader drag on one Zigbee scene reaches its lamps.

Runs where the API and MQTT are reachable, e.g. inside the API container:

    docker compose exec -T api python - --scene main < server/scripts/measure_drag.py

It sends a series of brightness PATCH requests to one part (--part, default 1) of the scene, records
commands for the scene's MQTT group, the part's group and the part's active lamps, then reads each
of those lamps back and prints a JSON summary.
Use --group if the Zigbee2MQTT group name differs from the scene ID.
Count `Failed to send ... BUSY` in the Zigbee2MQTT log over the same window separately.
"""

import argparse
import json
import threading
import time
import urllib.request
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

_MAX_ZIGBEE_LEVEL = 254


def patch(api: str, scene: str, body: dict[str, Any]) -> float:
    """Send one PATCH and return its round trip in seconds."""
    request = urllib.request.Request(  # noqa: S310 - local API URL
        f"{api}/api/zones/{scene}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="PATCH",
    )
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
        response.read()
    return time.monotonic() - started


def reported_brightness(payload: dict[str, Any]) -> float | None:
    """Return a numeric Zigbee brightness level from a report, if present."""
    value = payload.get("brightness")
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= _MAX_ZIGBEE_LEVEL
    ):
        return value
    return None


def main() -> None:  # noqa: C901, PLR0915 - a linear measurement script
    """Run one drag and print the summary."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--mqtt", default="mosquitto")
    parser.add_argument("--scene", default="main")
    parser.add_argument("--group", help="Zigbee2MQTT group name (defaults to the scene ID)")
    parser.add_argument("--field", default="brightness", choices=["brightness"])
    parser.add_argument("--part", type=int, default=1, help="subscene number (from 1)")
    parser.add_argument("--start", type=float, default=20)
    parser.add_argument("--end", type=float, default=80)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--duration", type=float, default=3)
    parser.add_argument("--settle", type=float, default=4)
    parser.add_argument("--pause", type=float, default=12, help="wait first: the window drains")
    args = parser.parse_args()

    time.sleep(args.pause)
    with urllib.request.urlopen(f"{args.api}/api/state", timeout=5) as response:  # noqa: S310
        scene = json.load(response)["zones"][args.scene]
    with urllib.request.urlopen(f"{args.api}/api/config", timeout=5) as response:  # noqa: S310
        config = next(s for s in json.load(response)["scenes"] if s["id"] == args.scene)
    subscenes: list[list[str]] = config["subscenes"]
    if not 1 <= args.part <= len(subscenes):
        parser.exit(1, f"Scene {args.scene} has no part {args.part}.\n")
    lamps: list[str] = [lamp for lamp in scene["active"] if lamp in subscenes[args.part - 1]]
    if not scene["power"]:
        parser.exit(1, f"Scene {args.scene} is off.\n")
    if not lamps:
        parser.exit(1, f"Scene {args.scene} has no active lamps in part {args.part}.\n")
    group = args.group or args.scene
    groups = {group, f"{group}_part{args.part}"} if len(subscenes) > 1 else {group}
    report_topics = {f"zigbee2mqtt/{lamp}" for lamp in lamps}
    command_topics = {f"{topic}/set" for topic in report_topics} | {
        f"zigbee2mqtt/{name}/set" for name in groups
    }
    events: list[tuple[float, str, dict[str, Any]]] = []
    lock = threading.Lock()

    def on_message(_c: object, _u: object, message: mqtt.MQTTMessage) -> None:
        try:
            payload = json.loads(message.payload)
        except ValueError:
            return
        if not isinstance(payload, dict):
            return
        with lock:
            events.append((time.monotonic(), message.topic, payload))

    client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id="shm-measure")
    client.on_message = on_message
    client.connect(args.mqtt)
    client.subscribe([(topic, 0) for topic in sorted(command_topics | report_topics)])
    client.loop_start()
    time.sleep(0.5)

    values = [
        args.start + (args.end - args.start) * i / (args.steps - 1) for i in range(args.steps)
    ]
    rtts = []
    started = time.monotonic()
    for i, value in enumerate(values):
        rtts.append(patch(args.api, args.scene, {"parts": {str(args.part): {args.field: value}}}))
        delay = started + (i + 1) * args.duration / args.steps - time.monotonic()
        if delay > 0:
            time.sleep(delay)
    released = time.monotonic()
    time.sleep(args.settle)

    # Read every lamp back: the reports above are partly optimistic.
    read_from = time.monotonic()
    requested_at: dict[str, float] = {}
    for lamp in lamps:
        requested_at[lamp] = time.monotonic()
        client.publish(f"zigbee2mqtt/{lamp}/get", json.dumps({args.field: ""}))
        time.sleep(0.3)
    time.sleep(2)
    client.loop_stop()
    client.disconnect()

    with lock:
        log = list(events)
    commands = [
        (t, topic, p) for t, topic, p in log if topic in command_topics and started <= t < read_from
    ]
    drag_commands = [c for c in commands if c[0] <= released]
    target = round(args.end * _MAX_ZIGBEE_LEVEL / 100)

    def matches(value: float | None) -> bool:
        return value is not None and abs(value - target) <= 1

    reports = [
        (t, topic, value)
        for t, topic, payload in log
        if topic in report_topics and (value := reported_brightness(payload)) is not None
    ]
    caught_up: dict[str, float | None] = {}
    for lamp in lamps:
        own = [
            (t, v)
            for t, topic, v in reports
            if topic == f"zigbee2mqtt/{lamp}" and started <= t < read_from
        ]
        # The last time the lamp reached the final value and kept it.
        when = None
        for t, v in own:
            if not matches(v):
                when = None
            elif when is None:
                when = t
        caught_up[lamp] = round(when - released, 3) if when is not None else None
    read_back = {
        lamp: next(
            (
                v
                for t, topic, v in reversed(reports)
                if topic == f"zigbee2mqtt/{lamp}" and t >= requested_at[lamp]
            ),
            None,
        )
        for lamp in lamps
    }
    during = {
        lamp: len(
            {
                v
                for t, topic, v in reports
                if topic == f"zigbee2mqtt/{lamp}" and started <= t <= released
            },
        )
        for lamp in lamps
    }
    print(
        json.dumps(
            {
                "field": args.field,
                "part": args.part,
                "patches": len(values),
                "patch_rtt_ms_max": round(max(rtts) * 1000, 1),
                "mqtt_commands": len(commands),
                "mqtt_commands_during_drag": len(drag_commands),
                "first_command_ms": round((commands[0][0] - started) * 1000) if commands else None,
                "last_command_after_release_ms": round((commands[-1][0] - released) * 1000)
                if commands
                else None,
                "command_keys": sorted({k for _, _, p in commands for k in p}),
                "command_times_s": [round(t - started, 2) for t, _, _ in commands],
                "distinct_values_reported_during_drag": during,
                "caught_up_after_release_s": caught_up,
                "target": target,
                "read_back": read_back,
                "read_back_ok": bool(commands) and all(matches(v) for v in read_back.values()),
            },
            indent=1,
        ),
    )


if __name__ == "__main__":
    main()
