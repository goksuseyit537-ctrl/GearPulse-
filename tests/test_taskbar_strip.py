import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import gearpulse
import taskbar_strip
from taskbar_strip import (
    Rect, TaskbarSpace, TaskbarStrip, strip_position, taskbar_is_on_screen,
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


class SwitchingTests(unittest.TestCase):
    """The strip and the tray icons must not take turns (seen on Windows 11)."""

    CROWDED = [Rect(left, 1032, left + 44, 1080) for left in range(0, 1650, 44)]

    def setUp(self):
        self.answers = []
        window = taskbar_strip._StripWindow.__new__(taskbar_strip._StripWindow)
        window.hwnd, window.user32 = 1, Mock()
        window.user32.GetDpiForWindow.return_value = 96
        window._content = lambda: ([("Headphones", 46, "headset")], "Headphones: 46%")
        window._on_available = self.answers.append
        window._available = window._drawn = window._placed = None
        window._visible = False
        window._scan_wanted, window._scan_now = threading.Event(), threading.Event()
        window._looks_without_room = set()
        window._monitor = lambda _taskbar: MONITOR
        window._fullscreen_window = lambda *_args: False
        window._paint = window._stay_above = window._set_tooltip = Mock()
        window._taskbar = lambda: (1, BAR, TRAY)
        self.window = window

    def look(self, number, buttons, tray=TRAY):
        self.window._space = TaskbarSpace(number, tray, buttons)
        self.window._refresh()

    def test_an_older_look_at_a_moved_tray_changes_nothing(self):
        self.look(1, [])
        moved = Rect(1600, 1032, 1920, 1080)
        self.look(2, self.CROWDED, moved)
        self.look(3, self.CROWDED, moved)
        self.assertEqual(self.answers, [True])
        self.assertTrue(self.window._visible)
        self.assertTrue(self.window._scan_now.is_set())

    def test_tray_icons_come_back_only_after_a_second_look_without_room(self):
        self.look(1, [])
        self.look(2, self.CROWDED)
        self.look(2, self.CROWDED)
        self.assertFalse(self.window._visible)  # never cover the buttons
        self.assertEqual(self.answers, [True])
        self.look(3, self.CROWDED)
        self.assertEqual(self.answers, [True, False])
        self.look(4, [])
        self.assertEqual(self.answers, [True, False, True])

    def test_a_failed_look_uses_tray_icons_at_once(self):
        self.look(0, [Rect(-sys.maxsize, 0, sys.maxsize, 1)], None)
        self.assertEqual(self.answers, [False])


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
