import unittest
from unittest.mock import Mock, patch

import gearpulse


class LowBatteryWarningTests(unittest.TestCase):
    def setUp(self):
        self.app = Mock(spec=gearpulse.TrayApp)
        self.app.include_nearby = False
        self.warning_state = patch.object(gearpulse, "warned_devices", set())
        self.warning_state.start()
        self.addCleanup(self.warning_state.stop)

    def refresh(self, level, identifier="AABBCCDDEEFF", kind="headset", name="Headphones"):
        devices = {identifier: (name, level, kind)}
        with patch.object(gearpulse, "read_batteries", return_value=devices):
            gearpulse.refresh_devices(self.app)
        self.app.update.assert_called_with(devices)

    def refresh_without_devices(self):
        with patch.object(gearpulse, "read_batteries", return_value={}):
            gearpulse.refresh_devices(self.app)
        self.app.update.assert_called_with({})

    def test_low_battery_warns_only_once_across_repeated_scans(self):
        self.refresh(gearpulse.LOW_BATTERY)
        self.refresh(gearpulse.LOW_BATTERY - 1)
        self.app.notify_low_battery.assert_called_once_with(
            "AABBCCDDEEFF", "Headphones", gearpulse.LOW_BATTERY, "headset"
        )

    def test_missing_scans_do_not_repeat_low_battery_warning(self):
        self.refresh(10)
        self.refresh_without_devices()
        self.refresh_without_devices()
        self.refresh(9)
        self.app.notify_low_battery.assert_called_once()

    def test_missing_battery_value_does_not_repeat_warning(self):
        self.refresh(10)
        self.refresh(None)
        self.refresh(9)
        self.app.notify_low_battery.assert_called_once()

    def test_charge_above_threshold_allows_a_new_warning(self):
        self.refresh(10)
        self.refresh_without_devices()
        self.refresh(gearpulse.LOW_BATTERY + 1)
        self.refresh(gearpulse.LOW_BATTERY)
        self.assertEqual(self.app.notify_low_battery.call_count, 2)

    def test_threshold_value_does_not_reset_warning(self):
        self.refresh(10)
        self.refresh(gearpulse.LOW_BATTERY)
        self.refresh(9)
        self.app.notify_low_battery.assert_called_once()

    def test_different_device_kind_gets_its_own_warning(self):
        self.refresh(10)
        self.refresh(9, kind="other")
        self.assertEqual(self.app.notify_low_battery.call_count, 2)
        self.app.notify_low_battery.assert_called_with(
            "AABBCCDDEEFF", "Headphones", 9, "other"
        )

    def test_different_device_gets_its_own_warning(self):
        self.refresh(10)
        self.refresh(9, identifier="112233445566")
        self.refresh(8)
        self.assertEqual(self.app.notify_low_battery.call_count, 2)

    def test_renaming_device_does_not_repeat_warning(self):
        self.refresh(10)
        self.refresh(9, name="Renamed headphones")
        self.app.notify_low_battery.assert_called_once()

    def test_missing_battery_does_not_warn_before_first_low_reading(self):
        self.refresh(None)
        self.refresh(gearpulse.LOW_BATTERY + 1)
        self.app.notify_low_battery.assert_not_called()
        self.refresh(10)
        self.app.notify_low_battery.assert_called_once()


if __name__ == "__main__":
    unittest.main()
