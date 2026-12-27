import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import gearpulse
import taskbar_strip
from taskbar_strip import (
    Rect, TaskbarStrip, strip_position, taskbar_is_on_screen,
)

BAR = Rect(0, 1032, 1920, 1080)
TRAY = Rect(1700, 1032, 1920, 1080)
MONITOR = Rect(0, 0, 1920, 1080)


class PlacementTests(unittest.TestCase):
    @staticmethod
    def button(left, right):
        return Rect(left, 1032, right, 1080)

    def test_strip_sits_directly_left_of_the_tray(self):
        buttons = [self.button(700, 744), self.button(900, 944), self.button(1710, 1740),
                   Rect(1690, 0, 1690, 0)]
        self.assertEqual(strip_position(BAR, TRAY, buttons, 80), (1620, 1032))
        self.assertEqual(strip_position(BAR, TRAY, [], 80), (1620, 1032))

    def test_no_place_when_taskbar_buttons_need_the_room(self):
        crowded = [self.button(left, left + 44) for left in range(0, 1650, 44)]
        self.assertIsNone(strip_position(BAR, TRAY, crowded, 80))

    def test_weather_button_beside_the_tray_is_not_covered(self):
        buttons = [self.button(0, 44), self.button(400, 444), self.button(1550, 1690)]
        self.assertEqual(strip_position(BAR, TRAY, buttons, 80), (1470, 1032))

    def test_unknown_space_means_no_place(self):
        everything = [Rect(-sys.maxsize, 0, sys.maxsize, 1)]
        self.assertIsNone(strip_position(BAR, TRAY, everything, 80))

    def test_no_place_on_a_vertical_taskbar(self):
        self.assertIsNone(strip_position(Rect(0, 0, 62, 1080), Rect(0, 900, 62, 1080), [], 50))

    def test_auto_hidden_taskbar_is_not_on_screen(self):
        self.assertTrue(taskbar_is_on_screen(BAR, MONITOR))
        self.assertFalse(taskbar_is_on_screen(Rect(0, 1078, 1920, 1126), MONITOR))

    def test_only_a_window_over_the_whole_screen_is_fullscreen(self):
        self.assertTrue(MONITOR.covers(MONITOR))
        self.assertFalse(Rect(-8, -8, 1928, 1040).covers(MONITOR))


class FallbackTests(unittest.TestCase):
    DEVICES = {
        "A": ("Headphones", 46, "headset"),
        "B": ("Aerox 3", 80, "mouse"),
    }

    def setUp(self):
        gearpulse.stop_requested.clear()
        icon = patch.object(gearpulse.pystray, "Icon", side_effect=lambda *_a, **_k: Mock())
        icon.start()
        self.addCleanup(icon.stop)
        strip = patch.object(gearpulse, "TaskbarStrip")
        strip.start()
        self.addCleanup(strip.stop)
        self.app = gearpulse.TrayApp()

    def test_strip_gets_devices_and_one_tray_icon_stays(self):
        self.app.update(self.DEVICES)
        self.assertEqual(list(self.app.icons), [gearpulse._OVERVIEW_ICON])
        devices, tooltip = self.app.strip.show.call_args.args
        self.assertEqual(devices, list(self.DEVICES.values()))
        self.assertEqual(tooltip, "Headphones: 46%\nAerox 3: 80%")

    def test_per_device_icons_replace_the_strip_and_go_away_again(self):
        self.app.update(self.DEVICES)
        self.app._on_strip_available(False)
        self.assertEqual(set(self.app.icons), {"headset:a", "mouse:b"})
        self.app._on_strip_available(True)
        self.assertEqual(list(self.app.icons), [gearpulse._OVERVIEW_ICON])

    def test_strip_is_empty_without_devices_or_with_an_error(self):
        for devices, status in (({}, None), ({}, "Battery information unavailable")):
            with self.subTest(status=status):
                self.app.update(devices, status)
                self.assertEqual(self.app.strip.show.call_args.args[0], [])
                self.assertEqual(list(self.app.icons), ["__status__"])

    def test_low_battery_message_uses_the_remaining_icon(self):
        self.app.update(self.DEVICES)
        self.app.notify_low_battery("A", "Headphones", 9, "headset")
        self.app.icons[gearpulse._OVERVIEW_ICON].notify.assert_called_once()


@unittest.skipUnless(sys.platform == "win32", "opens a real window")
class WindowsStripTests(unittest.TestCase):
    def test_strip_starts_answers_and_stops_without_an_error(self):
        answered = threading.Event()
        answers = []

        def on_available(available):
            answers.append(available)
            answered.set()

        strip = TaskbarStrip(lambda: None, on_available)
        with patch.object(taskbar_strip, "log_failure") as failure:
            strip.show([("Headphones", 46, "headset")], "Headphones: 46%")
            self.addCleanup(strip.stop)
            # Room or not depends on the machine; both are valid answers.
            answered.wait(15)
            time.sleep(1)
            strip.stop()
        failure.assert_not_called()
        self.assertFalse(strip._thread.is_alive())
        self.assertTrue(answers)


if __name__ == "__main__":
    unittest.main()
