"""Privacy regressions: discovering an advertiser does not authorize connecting."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import ble_scanner
import gearpulse

CONNECTED = "AABBCCDDEEFF"
NEARBY = "112233445566"
ADVERTISEMENTS = {
    "connected": (
        SimpleNamespace(address="AA:BB:CC:DD:EE:FF", name="My headphones"),
        SimpleNamespace(local_name=None),
    ),
    "nearby": (
        SimpleNamespace(address="11:22:33:44:55:66", name="Nearby phone"),
        SimpleNamespace(local_name=None),
    ),
}


class PrivacyScannerTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_scanner_does_not_discover_or_connect(self):
        with (
            patch.object(ble_scanner.BleakScanner, "discover", new_callable=AsyncMock) as discover,
            patch.object(ble_scanner, "BleakClient") as client,
        ):
            self.assertEqual(await ble_scanner.scan_ble_devices(), [])
        discover.assert_not_awaited()
        client.assert_not_called()

    async def test_connected_allowlist_is_normalized_before_client_creation(self):
        connected_device = ADVERTISEMENTS["connected"][0]

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                pass

            async def read_gatt_char(self, _uuid):
                return b"\x4b"

        with (
            patch.object(ble_scanner.BleakScanner, "discover", new=AsyncMock(return_value=ADVERTISEMENTS)),
            patch.object(ble_scanner, "BleakClient", return_value=Client()) as client,
        ):
            result = await ble_scanner.scan_ble_devices(
                connected_addresses=frozenset({"aa-bb-cc-dd-ee-ff"}),
            )
        self.assertEqual(result, [("AA:BB:CC:DD:EE:FF", "My headphones", 75)])
        self.assertEqual(client.call_count, 1)
        self.assertIs(client.call_args.args[0], connected_device)

    async def test_nearby_opt_in_lists_advertisers_without_connecting(self):
        with (
            patch.object(ble_scanner.BleakScanner, "discover", new=AsyncMock(return_value=ADVERTISEMENTS)),
            patch.object(ble_scanner, "BleakClient") as client,
        ):
            result = await ble_scanner.scan_ble_devices(include_nearby=True)
        self.assertEqual(len(result), 2)
        self.assertTrue(all(level is None for _address, _name, level in result))
        client.assert_not_called()

    async def test_opt_in_still_reads_only_connected_device_battery(self):
        with (
            patch.object(ble_scanner.BleakScanner, "discover", new=AsyncMock(return_value=ADVERTISEMENTS)),
            patch.object(ble_scanner, "read_battery_level", new=AsyncMock(return_value=75)) as read,
        ):
            result = await ble_scanner.scan_ble_devices(
                connected_addresses=frozenset({CONNECTED}), include_nearby=True,
            )
        self.assertEqual(result, [
            ("AA:BB:CC:DD:EE:FF", "My headphones", 75),
            ("11:22:33:44:55:66", "Nearby phone", None),
        ])
        self.assertEqual(read.await_count, 1)
        self.assertIs(read.call_args.args[0], ADVERTISEMENTS["connected"][0])


class PrivacyReaderTests(unittest.TestCase):
    def test_default_shows_connected_devices_without_scanning(self):
        connected = {CONNECTED: ("My headphones", 75, "headset")}
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_read_batteries_windows", return_value=connected),
            patch.object(ble_scanner, "scan_ble_devices_sync") as scan,
        ):
            self.assertEqual(gearpulse.read_batteries(), connected)
        scan.assert_not_called()

    def test_opt_in_adds_strangers_and_keeps_connected_devices(self):
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_read_batteries_windows", return_value={
                CONNECTED: ("My headphones", 75, "headset"),
            }),
            patch.object(ble_scanner, "scan_ble_devices_sync", return_value=[
                ("AA:BB:CC:DD:EE:FF", "My headphones", None),
                ("11:22:33:44:55:66", "Nearby phone", None),
            ]) as scan,
        ):
            result = gearpulse.read_batteries(include_nearby=True)
        self.assertEqual(result, {
            CONNECTED: ("My headphones", 75, "headset"),
            NEARBY: ("Nearby phone", None, "phone"),
        })
        scan.assert_called_once_with(
            connected_addresses=frozenset({CONNECTED}), include_nearby=True,
        )

    def test_connected_reader_failure_does_not_scan_by_default(self):
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_read_batteries_windows", side_effect=OSError("Windows failed")),
            patch.object(ble_scanner, "scan_ble_devices_sync") as scan,
            self.assertRaisesRegex(OSError, "Windows failed"),
        ):
            gearpulse.read_batteries()
        scan.assert_not_called()

    def test_opt_in_after_windows_failure_has_no_authorized_connections(self):
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_read_batteries_windows", side_effect=OSError("Windows failed")),
            patch.object(ble_scanner, "scan_ble_devices_sync", return_value=[
                ("11:22:33:44:55:66", "Nearby phone", None),
            ]) as scan,
        ):
            result = gearpulse.read_batteries(include_nearby=True)
        self.assertIn(NEARBY, result)
        scan.assert_called_once_with(connected_addresses=frozenset(), include_nearby=True)

    def test_scan_failure_preserves_windows_connected_devices(self):
        expected = {CONNECTED: ("My headphones", 60, "headset")}
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_read_batteries_windows", return_value=expected.copy()),
            patch.object(ble_scanner, "scan_ble_devices_sync", side_effect=OSError("BLE failed")),
        ):
            self.assertEqual(gearpulse.read_batteries(include_nearby=True), expected)

    def test_sync_adapter_forwards_privacy_settings(self):
        with patch.object(ble_scanner, "scan_ble_devices", new=AsyncMock(return_value=[])) as scan:
            self.assertEqual(ble_scanner.scan_ble_devices_sync(
                connected_addresses=frozenset({CONNECTED}), include_nearby=True,
            ), [])
        scan.assert_awaited_once_with(
            connected_addresses=frozenset({CONNECTED}), include_nearby=True,
        )


class PrivacyMenuTests(unittest.TestCase):
    def tearDown(self):
        gearpulse.refresh_requested.clear()

    def test_menu_starts_off_toggles_both_ways_and_requests_refresh(self):
        app = gearpulse.TrayApp()
        icon = Mock()
        app.icons["test"] = icon
        item = next(item for item in app._menu().items if "nearby" in item.text)
        self.assertFalse(item.checked)
        item(None)
        self.assertTrue(item.checked)
        self.assertTrue(gearpulse.refresh_requested.is_set())
        gearpulse.refresh_requested.clear()
        item(None)
        self.assertFalse(item.checked)
        self.assertTrue(gearpulse.refresh_requested.is_set())
        self.assertEqual(icon.update_menu.call_count, 2)
        self.assertFalse(gearpulse.TrayApp().include_nearby)

    def test_refresh_passes_option_and_discards_result_when_option_changes(self):
        app = gearpulse.TrayApp()
        app.include_nearby = True
        app.update = Mock()

        def scan(*, include_nearby):
            self.assertTrue(include_nearby)
            app.include_nearby = False
            return {NEARBY: ("Nearby phone", None, "phone")}

        with patch.object(gearpulse, "read_batteries", side_effect=scan):
            gearpulse.refresh_devices(app)
        app.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
