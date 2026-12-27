import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import gearpulse
import taskbar_strip
from taskbar_strip import (
    Rect, TaskbarStrip, right_edge_of_buttons, strip_position, taskbar_is_on_screen,
)

BAR = Rect(0, 1032, 1920, 1080)
TRAY = Rect(1700, 1032, 1920, 1080)
MONITOR = Rect(0, 0, 1920, 1080)


class PlacementTests(unittest.TestCase):
    def test_strip_sits_directly_left_of_the_tray(self):
        self.assertEqual(strip_position(BAR, TRAY, 1200, 80), (1620, 1032))

    def test_no_place_when_taskbar_buttons_need_the_room(self):
        self.assertIsNone(strip_position(BAR, TRAY, 1621, 80))

    def test_no_place_on_a_vertical_taskbar(self):
        self.assertIsNone(strip_position(Rect(0, 0, 62, 1080), Rect(0, 900, 62, 1080), 0, 50))

    def test_buttons_right_edge_ignores_tray_and_empty_buttons(self):
        buttons = [Rect(700, 1032, 744, 1080), Rect(900, 1032, 944, 1080),
                   Rect(1500, 0, 1500, 0), Rect(1710, 1032, 1740, 1080)]
        self.assertEqual(right_edge_of_buttons(buttons, BAR, TRAY), 944)
        self.assertEqual(right_edge_of_buttons([], BAR, TRAY), BAR.left)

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
