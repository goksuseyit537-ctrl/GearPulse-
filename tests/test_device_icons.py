import sys
import unittest

import device_icons
from device_icons import level_color, level_text, make_strip_image, make_tray_icon


class DeviceIconTests(unittest.TestCase):
    def test_level_text(self):
        for level, expected in ((46, "46%"), (0, "0%"), (100, "100%"), (None, "–")):
            with self.subTest(level=level):
                self.assertEqual(level_text(level), expected)

    def test_text_is_plain_and_only_red_when_low(self):
        for light in (False, True):
            plain = device_icons.glyph_color(light)
            self.assertEqual(level_color(21, light), plain)
            self.assertEqual(level_color(None, light), plain)
            self.assertNotEqual(level_color(20, light), plain)
        self.assertNotEqual(device_icons.glyph_color(True), device_icons.glyph_color(False))

    def test_every_type_has_its_own_glyph(self):
        self.assertEqual(len(set(device_icons.GLYPHS.values())), len(device_icons.GLYPHS))

    def test_strip_grows_with_devices_and_display_scaling(self):
        one = [("Headset", 46, "headset")]
        two = one + [("Mouse", 80, "mouse")]
        small = make_strip_image(one, 48, 1.0, False)
        self.assertEqual(small.height, 48)
        self.assertGreater(make_strip_image(two, 48, 1.0, False).width, small.width)
        self.assertGreater(make_strip_image(one, 72, 1.5, False).width, small.width * 1.3)

    def test_strip_has_no_click_through_holes(self):
        image = make_strip_image([("Headset", 46, "headset")], 48, 1.0, False)
        self.assertGreater(image.getchannel("A").getextrema()[0], 0)

    def test_long_lists_stay_short_and_keep_devices_with_a_reading(self):
        silent = [(f"Nearby {n}", None, "other") for n in range(30)]
        measured = [("Headset", 46, "headset")]
        capped = make_strip_image(silent + measured, 48, 1.0, False)
        first = make_strip_image(measured + silent, 48, 1.0, False)
        self.assertEqual(capped.tobytes(), first.tobytes())
        self.assertLess(capped.width, 48 * 8)

    def test_tray_number_does_not_touch_the_glyph(self):
        for level in (9, 75, 100):
            with self.subTest(level=level):
                icon = make_tray_icon(level, "mouse")
                self.assertEqual(icon.size, (64, 64))
                gap = icon.getchannel("A").crop((0, 34, 64, 36))
                self.assertIsNone(gap.getbbox())

    @unittest.skipUnless(sys.platform == "win32", "uses the Windows icon font")
    def test_windows_font_draws_a_different_picture_per_type(self):
        pictures = {
            kind: make_tray_icon(None, kind).tobytes() for kind in device_icons.GLYPHS
        }
        self.assertEqual(len(set(pictures.values())), len(pictures))
        # An unsupported character renders as the font's empty box.
        self.assertNotIn(self._missing_glyph(), pictures.values())

    @staticmethod
    def _missing_glyph():
        from unittest.mock import patch

        with patch.dict(device_icons.GLYPHS, {"missing": "\uffff"}):
            return make_tray_icon(None, "missing").tobytes()


if __name__ == "__main__":
    unittest.main()
