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
        for command, second_value, expected_ok in [
            (True, None, False),
            (True, 150, False),
            (False, 203, False),
            (True, 203, True),
        ]:
            with self.subTest(command=command, second_value=second_value):
                self.check_readback(command, second_value, expected_ok)

    def check_readback(self, command, second_value, expected_ok):
        self.stub_state(power=True, lamps=["one", "two"])
        self.stdout.truncate(0)
        self.stdout.seek(0)
        client = self.mqtt.return_value

        def emit(topic, value):
            message = SimpleNamespace(topic=topic, payload=json.dumps({"brightness": value}))
            client.on_message(client, None, message)

        def send_patch(*_args):
            if command:
                emit("zigbee2mqtt/main/set", 203)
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
        self.assertEqual(summary["read_back_ok"], expected_ok)
