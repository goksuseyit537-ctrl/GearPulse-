import unittest

import gearpulse


class DeviceKindTests(unittest.TestCase):
    def test_mouse_names_override_headset_brand_assumptions(self):
        for name in ("SteelSeries Mouse", "HyperX Pulsefire Mouse", "Bluetooth MOUSE", "Funk-Maus"):
            with self.subTest(name=name):
                self.assertEqual(gearpulse.device_kind(name), "mouse")

    def test_keyboard_names_override_headset_brand_assumptions(self):
        for name in ("SteelSeries Keyboard", "HyperX Alloy Keyboard", "Bluetooth KEYBOARD", "Funk-Tastatur"):
            with self.subTest(name=name):
                self.assertEqual(gearpulse.device_kind(name), "keyboard")

    def test_brand_alone_does_not_identify_a_headset(self):
        for name in ("SteelSeries", "HyperX", "SteelSeries Aerox 3", "HyperX Alloy Origins"):
            with self.subTest(name=name):
                self.assertEqual(gearpulse.device_kind(name), "other")

    def test_known_headsets_phones_and_controllers_stay_classified(self):
        examples = {
            "SteelSeries Arctis Nova 7": "headset",
            "Arctis 7": "headset",
            "HyperX Cloud II": "headset",
            "SteelSeries Wireless Headset": "headset",
            "HyperX Headphones": "headset",
            "Sony WH-1000XM5": "headset",
            "Galaxy Buds": "headset",
            "AirPods Pro": "headset",
            "iPhone 15": "phone",
            "Smartphone": "phone",
            "Pixel 9": "phone",
            "My Phone": "phone",
            "Xbox Wireless Controller": "controller",
        }
        for name, expected in examples.items():
            with self.subTest(name=name):
                self.assertEqual(gearpulse.device_kind(name), expected)

    def test_microphone_is_not_a_phone(self):
        for name in ("Microphone", "HyperX QuadCast Microphone", "SteelSeries Microphone"):
            with self.subTest(name=name):
                self.assertEqual(gearpulse.device_kind(name), "other")

    def test_metadata_can_identify_input_devices(self):
        for name, metadata, expected in (
            ("SteelSeries Aerox 3", "Bluetooth mouse", "mouse"),
            ("HyperX Alloy", "Bluetooth keyboard", "keyboard"),
            ("Unknown", "WIRELESS MOUSE", "mouse"),
            ("Unknown", "Tastatur", "keyboard"),
        ):
            with self.subTest(name=name, metadata=metadata):
                self.assertEqual(gearpulse.device_kind(name, metadata), expected)

    def test_input_device_icons_are_distinct_and_preserve_battery_area(self):
        for level in (None, 9, 75, 100):
            with self.subTest(level=level):
                mouse = gearpulse.make_device_icon(level, "mouse")
                keyboard = gearpulse.make_device_icon(level, "keyboard")
                headset = gearpulse.make_device_icon(level, "headset")
                other = gearpulse.make_device_icon(level, "other")
                self.assertEqual(mouse.size, (64, 64))
                self.assertEqual(keyboard.mode, "RGBA")
                self.assertNotEqual(mouse.tobytes(), keyboard.tobytes())
                self.assertNotEqual(mouse.tobytes(), headset.tobytes())
                self.assertNotEqual(keyboard.tobytes(), other.tobytes())
                self.assertEqual(
                    mouse.crop((0, 42, 64, 64)).tobytes(),
                    other.crop((0, 42, 64, 64)).tobytes(),
                )
                self.assertEqual(
                    keyboard.crop((0, 42, 64, 64)).tobytes(),
                    other.crop((0, 42, 64, 64)).tobytes(),
                )

    def test_input_device_tooltips_name_the_kind(self):
        for kind, label in (("mouse", "Mouse"), ("keyboard", "Keyboard")):
            for level in (None, 75):
                with self.subTest(kind=kind, level=level):
                    tooltip = gearpulse.format_device_tooltip("Test device", level, kind)
                    self.assertIn(f"{label}: Test device", tooltip)
                    self.assertIn("no battery value" if level is None else "75%", tooltip)


if __name__ == "__main__":
    unittest.main()
