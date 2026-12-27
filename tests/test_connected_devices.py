"""Which devices count as connected, and where their battery level comes from."""

import asyncio
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import gearpulse
from gearpulse import ConnectedDevice

HEADSET = "00A41C94297E"
CONTROLLER = "ACFD93112233"


class JoinTests(unittest.TestCase):
    def setUp(self):
        known = patch.object(gearpulse, "known_kinds", {})
        known.start()
        self.addCleanup(known.stop)
        log = patch.object(gearpulse, "log_failure")
        self.log = log.start()
        self.addCleanup(log.stop)

    def connected(self, classic, ble):
        async def ble_devices():
            if isinstance(ble, Exception):
                raise ble
            return ble

        answer = {"side_effect": classic} if isinstance(classic, Exception) else {
            "return_value": classic
        }
        with (
            patch.object(gearpulse, "_connected_classic_devices", **answer),
            patch.object(gearpulse, "_connected_ble_devices", ble_devices),
        ):
            return gearpulse._connected_devices()

    def test_classic_and_ble_lists_are_joined(self):
        self.assertEqual(
            self.connected(
                {"A": ConnectedDevice("Cloud", "headset"), "B": ConnectedDevice()},
                {"A": ConnectedDevice("LE", "mouse", 55), "B": ConnectedDevice("Pad", "controller"),
                 "C": ConnectedDevice("Tag")},
            ),
            {"A": ConnectedDevice("Cloud", "headset", 55),
             "B": ConnectedDevice("Pad", "controller"), "C": ConnectedDevice("Tag")},
        )

    def test_one_failed_list_keeps_the_other(self):
        headset = {"A": ConnectedDevice("Cloud", "headset")}
        self.assertEqual(self.connected(headset, OSError("no BLE")), headset)
        self.assertEqual(self.connected(OSError("no classic"), headset), headset)
        self.assertEqual(self.log.call_count, 2)

    def test_a_failure_is_never_reported_as_nothing_connected(self):
        with self.assertRaises(OSError):
            self.connected(OSError("wrong structure size"), {})
        self.log.assert_called_once()
        self.assertEqual(self.connected({}, {}), {})

    def test_a_reported_type_survives_a_failed_question(self):
        self.connected({"A": ConnectedDevice("Aerox 3", "mouse")}, {})
        again = self.connected({"A": ConnectedDevice("Aerox 3")}, OSError("no BLE"))
        self.assertEqual(again["A"].kind, "mouse")


class WindowsDetailTests(unittest.TestCase):
    # Instance IDs as Windows builds them for one classic headset.
    HANDS_FREE = (
        r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&0EAF"
        r"\A&31DAB596&0&00A41C94297E_C00000000"
    )
    AUDIO = (
        r"BTHENUM\{0000110B-0000-1000-8000-00805F9B34FB}_LOCALMFG&0002"
        r"\A&31DAB596&0&00A41C94297E_C00000000"
    )
    DEVICE = r"BTHENUM\DEV_00A41C94297E\A&31DAB596&0&BLUETOOTHDEVICE_00A41C94297E"

    def test_headset_level_comes_from_its_hands_free_service(self):
        nodes = [
            (self.HANDS_FREE, "WH-CH720N Hands-Free AG", 46),
            (self.AUDIO, "WH-CH720N", None),
            (self.DEVICE, "WH-CH720N", None),
        ]
        connected = {HEADSET: ConnectedDevice("WH-CH720N", "headset")}
        expected = {HEADSET: ("WH-CH720N", 46, "headset")}
        self.assertEqual(gearpulse._join_windows_details(connected, nodes), expected)
        self.assertEqual(gearpulse._join_windows_details(connected, nodes[::-1]), expected)

    def test_address_is_found_in_device_and_service_ids(self):
        for device_id in (self.HANDS_FREE, self.AUDIO, self.DEVICE):
            with self.subTest(device_id=device_id):
                self.assertEqual(gearpulse._extract_bluetooth_address(device_id), HEADSET)
        self.assertIsNone(gearpulse._extract_bluetooth_address(
            r"BTHENUM\{0000110B-0000-1000-8000-00805F9B34FB}\7&54321"
        ))

    def test_disconnected_devices_are_ignored(self):
        self.assertEqual(
            gearpulse._join_windows_details({}, [(self.HANDS_FREE, "WH-CH720N", 46)]), {}
        )

    def test_connected_device_appears_without_details(self):
        connected = {
            CONTROLLER: ConnectedDevice("Wireless Controller", "controller"),
            HEADSET: ConnectedDevice(),
        }
        self.assertEqual(gearpulse._join_windows_details(connected, []), {
            CONTROLLER: ("Wireless Controller", None, "controller"),
            HEADSET: ("Bluetooth device", None, "other"),
        })

    def test_the_devices_own_answer_beats_the_stored_level(self):
        connected = {HEADSET: ConnectedDevice("Pad", "controller", 80)}
        devices = gearpulse._join_windows_details(connected, [(self.DEVICE, "Pad", 30)])
        self.assertEqual(devices[HEADSET][1], 80)


class _Closable(SimpleNamespace):
    def __enter__(self):
        return self

    def __exit__(self, *_error):
        return False


async def _answer(value):
    return value


def _fake_windows(infos, opened):
    """Stand in for the winrt packages, which exist on Windows only."""
    level = SimpleNamespace(
        read_value_with_cache_mode_async=lambda _mode: _answer(
            SimpleNamespace(status="success", value=b"\x50")
        )
    )
    service = _Closable(get_characteristics_for_uuid_async=lambda _uuid: _answer(
        SimpleNamespace(characteristics=[level])
    ))

    def device(identifier):
        opened.append(identifier)
        silent = identifier == "silent"
        return _answer(_Closable(
            bluetooth_address=int(CONTROLLER, 16) + silent,
            appearance=SimpleNamespace(raw_value=0x03C4),
            get_gatt_services_for_uuid_async=lambda _uuid: _answer(
                SimpleNamespace(services=[] if silent else [service])
            ),
        ))

    modules = {name: types.ModuleType(name) for name in (
        "winrt", "winrt.system", "winrt.windows", "winrt.windows.devices",
        "winrt.windows.devices.bluetooth",
        "winrt.windows.devices.bluetooth.genericattributeprofile",
        "winrt.windows.devices.enumeration",
    )}
    bluetooth = modules["winrt.windows.devices.bluetooth"]
    bluetooth.BluetoothCacheMode = SimpleNamespace(UNCACHED=1)
    bluetooth.BluetoothConnectionStatus = SimpleNamespace(CONNECTED=1)
    bluetooth.BluetoothLEDevice = SimpleNamespace(
        get_device_selector_from_connection_status=lambda _status: "connected",
        from_id_async=device,
    )
    modules["winrt.windows.devices.bluetooth.genericattributeprofile"].GattCommunicationStatus = (
        SimpleNamespace(SUCCESS="success")
    )
    async def find(selector, properties, kind):
        if kind != "endpoint" or "System.Devices.Aep.IsPaired" not in properties:
            raise AssertionError("Missing Windows pairing metadata")
        return infos

    modules["winrt.system"].unbox_boolean = bool
    modules["winrt.system"].unbox_string = str
    enumeration = modules["winrt.windows.devices.enumeration"]
    enumeration.DeviceInformationKind = SimpleNamespace(ASSOCIATION_ENDPOINT="endpoint")
    enumeration.DeviceInformation = SimpleNamespace(find_all_async=find)
    return patch.dict(sys.modules, modules)


class ConnectedBleTests(unittest.TestCase):
    @staticmethod
    def info(identifier, paired):
        return SimpleNamespace(
            id=identifier, name=identifier.title(), pairing=SimpleNamespace(is_paired=paired),
            properties={"System.Devices.Aep.IsConnected": True},
        )

    def test_saved_but_disconnected_device_is_never_opened(self):
        opened = []
        info = self.info("offline", True)
        info.properties["System.Devices.Aep.IsConnected"] = False
        with _fake_windows([info], opened):
            self.assertEqual(asyncio.run(gearpulse._connected_ble_devices()), {})
        self.assertEqual(opened, [])

    def test_windows_level_survives_failed_gatt_open(self):
        opened = []
        info = self.info("controller", True)
        info.properties["System.Devices.Aep.DeviceAddress"] = "AC:FD:93:11:22:33"
        with _fake_windows([info], opened):
            module = sys.modules["winrt.windows.devices.bluetooth"]
            module.BluetoothLEDevice.from_id_async = lambda _: _answer(None)
            found = asyncio.run(gearpulse._connected_ble_devices())
        nodes = [(r"BTHLE\DEV_" + CONTROLLER, "Controller", 83)]
        self.assertEqual(gearpulse._join_windows_details(found, nodes)[CONTROLLER][1], 83)

    def test_battery_is_read_without_a_scan_and_strangers_stay_out(self):
        opened = []
        infos = [self.info("gamepad", True), self.info("neighbour", False), self.info("silent", True)]
        with _fake_windows(infos, opened):
            devices = asyncio.run(gearpulse._connected_ble_devices())
        self.assertEqual(devices, {
            CONTROLLER: ConnectedDevice("Gamepad", "controller", 80),
            f"{int(CONTROLLER, 16) + 1:012X}": ConnectedDevice("Silent", "controller", None),
        })
        self.assertNotIn("neighbour", opened)


@unittest.skipUnless(sys.platform == "win32", "asks Windows")
class WindowsAnswersTests(unittest.TestCase):
    """Windows must accept the questions, even on a computer without Bluetooth."""

    def test_classic_list(self):
        # A wrong structure size is refused here with error 1306.
        self.assertIsInstance(gearpulse._connected_classic_devices(), dict)

    def test_ble_list(self):
        self.assertIsInstance(asyncio.run(gearpulse._connected_ble_devices()), dict)

    def test_device_details(self):
        self.assertIsInstance(gearpulse._windows_bluetooth_nodes({HEADSET}), list)


if __name__ == "__main__":
    unittest.main()
