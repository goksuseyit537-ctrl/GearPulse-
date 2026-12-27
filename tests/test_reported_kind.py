import asyncio
import sys
import unittest
from unittest.mock import patch

import gearpulse


class ReportedKindTests(unittest.TestCase):
    def setUp(self):
        known = patch.object(gearpulse, "known_kinds", {})
        known.start()
        self.addCleanup(known.stop)

    def test_classic_class_of_device(self):
        for value, expected in (
            (0x240404, "headset"), (0x240418, "headset"), (0x240414, "speaker"),
            (0x002580, "mouse"), (0x002540, "keyboard"), (0x0025C0, "keyboard"),
            (0x002508, "controller"), (0x5A020C, "phone"), (0, None), (0x240400, None),
        ):
            with self.subTest(value=hex(value)):
                self.assertEqual(gearpulse.kind_from_class(value), expected)

    def test_ble_appearance(self):
        for value, expected in (
            (0x03C1, "keyboard"), (0x03C2, "mouse"), (0x03C4, "controller"),
            (0x0040, "phone"), (0x0841, "speaker"), (0x0942, "headset"),
            (0x03C0, None), (0, None),
        ):
            with self.subTest(value=hex(value)):
                self.assertEqual(gearpulse.kind_from_appearance(value), expected)

    def test_classic_and_ble_lists_are_joined(self):
        async def ble():
            return {"A": "mouse", "B": "mouse", "C": None}

        with (
            patch.object(gearpulse, "_connected_bluetooth_classes_windows",
                         return_value={"A": 0x240404, "B": 0}),
            patch.object(gearpulse, "_connected_ble_kinds", ble),
        ):
            self.assertEqual(
                gearpulse._connected_device_kinds(),
                {"A": "headset", "B": "mouse", "C": None},
            )

    def test_ble_list_failure_keeps_the_classic_devices(self):
        async def broken():
            raise OSError("no BLE")

        with (
            patch.object(gearpulse, "_connected_bluetooth_classes_windows",
                         return_value={"A": 0x002580}),
            patch.object(gearpulse, "_connected_ble_kinds", broken),
            patch.object(gearpulse, "log_failure") as failure,
        ):
            self.assertEqual(gearpulse._connected_device_kinds(), {"A": "mouse"})
            failure.assert_called_once()

    def test_a_reported_type_survives_a_failed_question(self):
        async def broken():
            raise OSError("no BLE")

        gearpulse.known_kinds["A"] = "mouse"
        with (
            patch.object(gearpulse, "_connected_bluetooth_classes_windows",
                         return_value={"A": 0}),
            patch.object(gearpulse, "_connected_ble_kinds", broken),
            patch.object(gearpulse, "log_failure"),
        ):
            self.assertEqual(gearpulse._connected_device_kinds(), {"A": "mouse"})

    @unittest.skipUnless(sys.platform == "win32", "asks Windows")
    def test_windows_answers_the_ble_question(self):
        self.assertIsInstance(asyncio.run(gearpulse._connected_ble_kinds()), dict)


if __name__ == "__main__":
    unittest.main()
