"""Exercise the drag measurement with HTTP and MQTT stubs."""

import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import measure_drag


class MeasureDragTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(measure_drag.time, "sleep"))
        self.enterContext(patch("sys.argv", ["measure_drag.py", "--steps", "2"]))
        self.stdout = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.stderr = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.urlopen = self.enterContext(patch.object(measure_drag.urllib.request, "urlopen"))
        self.patch_scene = self.enterContext(patch.object(measure_drag, "patch", return_value=0.01))
        self.mqtt = self.enterContext(patch.object(measure_drag.mqtt, "Client"))

    def stub_state(self, *, power, lamps):
        state = {"zones": {"main": {"power": power, "active": lamps}}}
        self.urlopen.return_value = io.StringIO(json.dumps(state))

    def test_exits_before_patch_for_off_scene_or_empty_mask(self):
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

    def test_readback_requires_commands_and_matching_reports_from_every_lamp(self):
        for commands, second_value, expected_ok in [
            (["main"], None, False),
            (["main"], 150, False),
            ([], 203, False),
            (["main"], 203, True),
        ]:
            with self.subTest(commands=commands, second_value=second_value):
                summary = self.measure_readback(commands, second_value)
                self.assertEqual(summary["read_back_ok"], expected_ok)

    def test_other_scene_and_inactive_lamp_commands_cannot_satisfy_readback(self):
        summary = self.measure_readback(["other_group", "other_lamp", "inactive_lamp"], 203)

        self.assertFalse(summary["read_back_ok"])
        self.assertEqual(summary["mqtt_commands"], 0)
        self.assertEqual(summary["mqtt_commands_during_drag"], 0)

    def test_counts_only_overridden_group_and_active_lamp_commands(self):
        with patch("sys.argv", ["measure_drag.py", "--steps", "2", "--group", "room"]):
            summary = self.measure_readback(["main", "room", "one", "two", "inactive_lamp"], 203)

        self.assertEqual(summary["mqtt_commands"], 6)
        self.assertEqual(summary["mqtt_commands_during_drag"], 6)
        self.assertTrue(summary["read_back_ok"])

    def measure_readback(self, commands, second_value):
        self.stub_state(power=True, lamps=["one", "two"])
        self.stdout.truncate(0)
        self.stdout.seek(0)
        client = self.mqtt.return_value

        def emit(topic, value):
            message = SimpleNamespace(topic=topic, payload=json.dumps({"brightness": value}))
            client.on_message(client, None, message)

        def send_patch(*_args):
            for name in commands:
                emit(f"zigbee2mqtt/{name}/set", 203)
            return 0.01

        def read_lamp(topic, _payload):
            if topic == "zigbee2mqtt/one/get":
                emit("zigbee2mqtt/one", 203)
                emit("zigbee2mqtt/two", 203)  # Before lamp two's own read request.
            elif second_value is not None:
                emit("zigbee2mqtt/two", second_value)

        self.patch_scene.side_effect = send_patch
        client.publish.side_effect = read_lamp
        measure_drag.main()
        summary = json.loads(self.stdout.getvalue())
        self.assertEqual(summary["read_back"], {"one": 203, "two": second_value})
        return summary
