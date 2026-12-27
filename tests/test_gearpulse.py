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

    def test_windows_battery_properties_support_byte_and_uint32(self):
        self.assertEqual(gearpulse._parse_battery_level(b"\x4b", 0x03), 75)
        self.assertEqual(
            gearpulse._parse_battery_level((75).to_bytes(4, "little"), 0x07),
            75,
        )
        self.assertIsNone(gearpulse._parse_battery_level(b"\xff", 0x03))
        self.assertIsNone(gearpulse._parse_battery_level(b"\x4b", 0x07))

    def test_battery_percentage_is_legible_at_tray_size(self):
        for level in (9, 10, 75, 100):
            with self.subTest(level=level):
                icon = gearpulse.make_device_icon(level, "phone").resize((16, 16))
                pixels = icon.load()
                visible_number_pixels = sum(
                    1
                    for x in range(7, icon.width)
                    for y in range(14)
                    if pixels[x, y][3] > 200 and min(pixels[x, y][:3]) > 170
                )
                self.assertGreater(visible_number_pixels, 8)

    def test_only_device_ids_matching_connected_addresses_are_included(self):
        connected = {"001122AABBCC"}
        self.assertTrue(
            gearpulse._is_connected_bluetooth_device(
                r"BTHLE\DEV_001122AABBCC\7&12345&0&BLUETOOTHDEVICE_001122AABBCC",
                connected,
            )
        )
        self.assertFalse(
            gearpulse._is_connected_bluetooth_device(
                r"BTHENUM\DEV_FFEEDDCCBBAA\7&54321&0&BLUETOOTHDEVICE_FFEEDDCCBBAA",
                connected,
            )
        )
        self.assertFalse(
            gearpulse._is_connected_bluetooth_device(
                r"BTHENUM\{0000110b-0000-1000-8000-00805f9b34fb}\7&54321",
                connected,
            )
        )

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
