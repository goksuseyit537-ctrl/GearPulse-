import unittest
from unittest.mock import patch

import gearpulse


class DeviceDisplayTests(unittest.TestCase):
    def test_phone_names_are_classified(self):
        self.assertEqual(gearpulse.device_kind("iPhone 15"), "phone")
        self.assertEqual(gearpulse.device_kind("Pixel 9"), "phone")

    def test_headphones_and_controllers_are_classified(self):
        self.assertEqual(gearpulse.device_kind("Sony WH-1000XM5"), "headset")
        self.assertEqual(gearpulse.device_kind("Xbox Wireless Controller"), "controller")

    def test_battery_color_thresholds(self):
        self.assertEqual(gearpulse.battery_color(80), (34, 197, 94, 255))
        self.assertEqual(gearpulse.battery_color(50), (245, 158, 11, 255))
        self.assertEqual(gearpulse.battery_color(20), (239, 68, 68, 255))

    def test_missing_battery_is_explained_in_tooltip(self):
        tooltip = gearpulse.format_device_tooltip("My phone", None, "phone")
        self.assertIn("My phone", tooltip)
        self.assertIn("no battery value", tooltip)
        self.assertNotIn("None%", tooltip)

    def test_non_windows_platforms_are_not_supported(self):
        with patch.object(gearpulse.sys, "platform", "darwin"):
            with self.assertRaisesRegex(RuntimeError, "Windows only"):
                gearpulse.read_batteries()


if __name__ == "__main__":
    unittest.main()
