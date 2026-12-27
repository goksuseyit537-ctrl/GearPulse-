import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import ble_scanner


class BatteryLevelParsingTests(unittest.TestCase):
    def test_valid_battery_values(self):
        self.assertEqual(ble_scanner.parse_battery_level(b"\x00"), 0)
        self.assertEqual(ble_scanner.parse_battery_level(b"\x32"), 50)
        self.assertEqual(ble_scanner.parse_battery_level(b"\x64"), 100)

    def test_invalid_or_missing_battery_values(self):
        self.assertIsNone(ble_scanner.parse_battery_level(None))
        self.assertIsNone(ble_scanner.parse_battery_level(b""))
        self.assertIsNone(ble_scanner.parse_battery_level(b"\xff"))
        self.assertIsNone(ble_scanner.parse_battery_level("not bytes"))

    def test_address_normalization(self):
        self.assertEqual(
            ble_scanner.normalize_device_identifier("aa:bb:cc:dd:ee:ff"),
            "AABBCCDDEEFF",
        )
        self.assertEqual(
            ble_scanner.normalize_device_identifier("AABB-CCDD-EEFF"),
            "AABBCCDDEEFF",
        )


class BleDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_scan_keeps_devices_without_battery_data(self):
        class Device:
            def __init__(self, address, name):
                self.address = address
                self.name = name

        class Advertisement:
            local_name = None

        first = Device("AA:BB:CC:DD:EE:01", "Headphones")
        second = Device("AA:BB:CC:DD:EE:02", None)
        second_advertisement = Advertisement()
        second_advertisement.local_name = "Phone"

        async def fake_discover(*, timeout, return_adv):
            self.assertEqual(timeout, 1)
            self.assertTrue(return_adv)
            return {
                first.address: (first, Advertisement()),
                second.address: (second, second_advertisement),
            }

        class FakeClient:
            def __init__(self, device, timeout):
                self.device = device

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return False

            async def read_gatt_char(self, characteristic):
                self.assertEqual(characteristic, ble_scanner.BATTERY_LEVEL_UUID)
                if self.device.address.endswith("01"):
                    return b"\x4b"
                raise RuntimeError("Battery service is not available")

            def assertEqual(self, *args):
                unittest.TestCase().assertEqual(*args)

        with patch.object(
            ble_scanner.BleakScanner,
            "discover",
            new=AsyncMock(side_effect=fake_discover),
        ), patch.object(ble_scanner, "BleakClient", FakeClient):
            devices = await ble_scanner.scan_ble_devices(
                scan_seconds=1,
                connection_timeout=1,
                max_connections=2,
            )

        self.assertEqual(
            devices,
            [
                ("AA:BB:CC:DD:EE:01", "Headphones", 75),
                ("AA:BB:CC:DD:EE:02", "Phone", None),
            ],
        )

    async def test_scan_rejects_invalid_limits(self):
        with self.assertRaises(ValueError):
            await ble_scanner.scan_ble_devices(scan_seconds=0)
        with self.assertRaises(ValueError):
            await ble_scanner.scan_ble_devices(max_connections=0)


if __name__ == "__main__":
    unittest.main()
