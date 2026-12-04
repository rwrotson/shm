"""Exercise the drag measurement with HTTP and MQTT stubs."""

import io
import json
import unittest
from collections.abc import Iterable, Sequence
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import measure_drag


class MeasureDragTest(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch("measure_drag.time.sleep"))
        self.enterContext(patch("sys.argv", ["measure_drag.py", "--steps", "2"]))
        self.stdout = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.stderr = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.urlopen = self.enterContext(patch("measure_drag.urllib.request.urlopen"))
        self.patch_scene = self.enterContext(patch.object(measure_drag, "patch", return_value=0.01))
        self.mqtt = self.enterContext(patch("measure_drag.mqtt.Client"))

    def stub_state(
        self,
        *,
        power: bool,
        lamps: list[str],
        subscenes: list[list[str]] | None = None,
    ) -> None:
        state = {"zones": {"main": {"power": power, "active": lamps}}}
        config = {"scenes": [{"id": "main", "subscenes": subscenes or [["one", "two", "three"]]}]}

        def reply(url: str, **_kwargs: Any) -> io.StringIO:
            return io.StringIO(json.dumps(config if url.endswith("/api/config") else state))

        self.urlopen.side_effect = reply

    def test_exits_before_patch_for_off_scene_or_empty_mask(self) -> None:
        for power, lamps, message in [(False, ["one"], "is off"), (True, [], "no active lamps")]:
            with self.subTest(power=power, lamps=lamps):
                self.stub_state(power=power, lamps=lamps)
                self.stderr.truncate(0)
                self.stderr.seek(0)
                with self.assertRaises(SystemExit) as exited:
                    measure_drag.main()
                self.assertEqual(exited.exception.code, 1)
                self.assertIn(message, self.stderr.getvalue())
                self.patch_scene.assert_not_called()
                self.mqtt.assert_not_called()

    def test_drags_one_part_through_its_part_group(self) -> None:
        self.stub_state(
            power=True,
            lamps=["one", "two", "three"],
            subscenes=[["one"], ["two", "three"]],
        )
        client = self.mqtt.return_value
        with patch("sys.argv", ["measure_drag.py", "--steps", "2", "--part", "2"]):
            measure_drag.main()
        body = self.patch_scene.call_args.args[2]
        self.assertEqual(set(body["parts"]), {"2"})
        topics = {topic for topic, _ in client.subscribe.call_args.args[0]}
        self.assertIn("zigbee2mqtt/main_part2/set", topics)
        self.assertNotIn("zigbee2mqtt/one", topics)
        summary = json.loads(self.stdout.getvalue())
        self.assertEqual((summary["part"], set(summary["read_back"])), (2, {"two", "three"}))

    def test_rejects_unknown_part(self) -> None:
        self.stub_state(power=True, lamps=["one"])
        with (
            patch("sys.argv", ["measure_drag.py", "--part", "2"]),
            self.assertRaises(SystemExit) as exited,
        ):
            measure_drag.main()
        self.assertEqual(exited.exception.code, 1)
        self.patch_scene.assert_not_called()

    def test_readback_requires_commands_and_matching_reports_from_every_lamp(self) -> None:
        for commands, second_value, expected_ok in [
            (["main"], None, False),
            (["main"], 150, False),
            ([], 203, False),
            (["main"], 203, True),
        ]:
            with self.subTest(commands=commands, second_value=second_value):
                summary = self.measure_readback(commands, second_value)
                self.assertEqual(summary["read_back_ok"], expected_ok)

    def test_partial_reports_preserve_latest_brightness(self) -> None:
        invalid_reports = [
            None,
            {"brightness": None},
            {"brightness": "203"},
            {"brightness": True},
            {"brightness": float("nan")},
            {"brightness": 255},
        ]
        with patch("sys.argv", ["measure_drag.py", "--steps", "2", "--field", "brightness"]):
            for other_reports in ([{"state": "ON"}], invalid_reports):
                with self.subTest(other_reports=other_reports):
                    summary = self.measure_readback(["main"], 203, other_reports=other_reports)
                    self.assertTrue(summary["read_back_ok"])
                    self.assertEqual(summary["field"], "brightness")
                    self.assertEqual(
                        summary["distinct_values_reported_during_drag"],
                        {"one": 1, "two": 0},
                    )

    def test_report_before_first_patch_does_not_count_toward_drag_or_goal_arrival(self) -> None:
        self.stub_state(power=True, lamps=["one"])
        client = self.mqtt.return_value

        def emit_before_drag() -> None:
            self.patch_scene.assert_not_called()
            message = SimpleNamespace(topic="zigbee2mqtt/one", payload='{"brightness": 203}')
            client.on_message(client, None, message)

        client.loop_start.side_effect = emit_before_drag
        measure_drag.main()
        summary = json.loads(self.stdout.getvalue())

        self.assertEqual(self.patch_scene.call_count, 2)
        self.assertEqual(
            (summary["distinct_values_reported_during_drag"], summary["caught_up_after_release_s"]),
            ({"one": 0}, {"one": None}),
        )

    def test_rejects_hue_before_connecting(self) -> None:
        with (
            patch("sys.argv", ["measure_drag.py", "--field", "hue"]),
            self.assertRaises(SystemExit) as exited,
        ):
            measure_drag.main()
        self.assertEqual(exited.exception.code, 2)
        self.urlopen.assert_not_called()
        self.mqtt.assert_not_called()

    def test_other_scene_and_inactive_lamp_commands_cannot_satisfy_readback(self) -> None:
        summary = self.measure_readback(["other_group", "other_lamp", "inactive_lamp"], 203)

        self.assertFalse(summary["read_back_ok"])
        self.assertEqual(summary["mqtt_commands"], 0)
        self.assertEqual(summary["mqtt_commands_during_drag"], 0)

    def test_counts_only_overridden_group_and_active_lamp_commands(self) -> None:
        with patch("sys.argv", ["measure_drag.py", "--steps", "2", "--group", "room"]):
            summary = self.measure_readback(["main", "room", "one", "two", "inactive_lamp"], 203)

        self.assertEqual(summary["mqtt_commands"], 6)
        self.assertEqual(summary["mqtt_commands_during_drag"], 6)
        self.assertTrue(summary["read_back_ok"])

    def measure_readback(  # noqa: C901 - one stubbed broker session
        self,
        commands: Sequence[str],
        second_value: int | None,
        *,
        other_reports: Iterable[Any] = (),
    ) -> dict[str, Any]:
        self.stub_state(power=True, lamps=["one", "two"])
        self.stdout.truncate(0)
        self.stdout.seek(0)
        client = self.mqtt.return_value

        def emit(topic: str, payload: Any) -> None:
            message = SimpleNamespace(topic=topic, payload=json.dumps(payload))
            client.on_message(client, None, message)

        def send_patch(*_args: Any) -> float:
            for name in commands:
                emit(f"zigbee2mqtt/{name}/set", {"brightness": 203})
            emit("zigbee2mqtt/one", {"brightness": 203})
            for report in other_reports:
                emit("zigbee2mqtt/one", report)
            return 0.01

        def read_lamp(topic: str, _payload: Any) -> None:
            if topic == "zigbee2mqtt/one/get":
                emit("zigbee2mqtt/one", {"brightness": 150})
                emit("zigbee2mqtt/one", {"brightness": 203})
                for report in other_reports:
                    emit("zigbee2mqtt/one", report)
                # Before lamp two's own read request.
                emit("zigbee2mqtt/two", {"brightness": 203})
            elif second_value is not None:
                emit("zigbee2mqtt/two", {"brightness": second_value})

        self.patch_scene.side_effect = send_patch
        client.publish.side_effect = read_lamp
        measure_drag.main()
        summary: dict[str, Any] = json.loads(self.stdout.getvalue())
        self.assertEqual(summary["read_back"], {"one": 203, "two": second_value})
        return summary
