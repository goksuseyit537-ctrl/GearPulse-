import asyncio
from contextlib import ExitStack, redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import ble_scanner
import gearpulse
import local_log


class LocalLogTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.dict(os.environ, {"LOCALAPPDATA": self.root}))
        self.stack.enter_context(patch.object(local_log, "_last_written", {}))
        self.path = Path(self.root) / "GearPulse" / "gearpulse.log"

    def test_writes_local_timestamp_operation_and_exception_class_only(self):
        local_log.log_failure("Windows battery reader", RuntimeError("PRIVATE DEVICE AA:BB"))
        text = self.path.read_text()
        self.assertRegex(text, r"\d{4}-\d{2}-\d{2} .*ERROR Windows battery reader: RuntimeError")
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn("AA:BB", text)

    def test_windows_error_code_is_kept_without_its_text(self):
        error = OSError("PRIVATE")
        error.winerror = 1306
        local_log.log_failure("Bluetooth connection list", error)
        text = self.path.read_text()
        self.assertIn("Bluetooth connection list: OSError (Windows error 0x51a)", text)
        self.assertNotIn("PRIVATE", text)

    def test_fallback_path_when_localappdata_is_unset(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            local_log.Path, "home", return_value=Path(self.root)
        ):
            self.assertEqual(
                local_log._log_path(),
                Path(self.root) / "AppData" / "Local" / "GearPulse" / "gearpulse.log",
            )

    def test_repeated_failures_are_limited_by_operation_not_device_or_error(self):
        with patch.object(local_log.time, "monotonic", side_effect=[0, 1, 299, 300]):
            local_log.log_failure("BLE battery read", RuntimeError("device one"))
            local_log.log_failure("BLE battery read", OSError("device two"))
            local_log.log_failure("BLE battery read", TimeoutError("device three"))
            local_log.log_failure("BLE battery read", TimeoutError("device four"))
        lines = self.path.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("RuntimeError", lines[0])
        self.assertIn("TimeoutError", lines[1])

    def test_different_operations_are_not_suppressed(self):
        local_log.log_failure("Windows battery reader", OSError())
        local_log.log_failure("BLE scan", RuntimeError())
        self.assertEqual(len(self.path.read_text().splitlines()), 2)

    def test_rotation_keeps_only_two_backups(self):
        with patch.object(local_log, "_MAX_BYTES", 160), patch.object(
            local_log, "_REPEAT_SECONDS", 0
        ):
            for _ in range(30):
                local_log.log_failure("BLE scan", OSError())
        files = list(self.path.parent.iterdir())
        self.assertEqual(
            {p.name for p in files},
            {"gearpulse.log", "gearpulse.log.1", "gearpulse.log.2"},
        )
        for path in files:
            self.assertLessEqual(path.stat().st_size, 160)

    def test_directory_and_open_failures_do_not_escape_or_print(self):
        with patch.object(
            local_log.Path, "mkdir", side_effect=PermissionError("read only")
        ), redirect_stderr(io.StringIO()) as stderr:
            local_log.log_failure("Windows battery reader", RuntimeError())
            self.assertEqual(stderr.getvalue(), "")
        with patch.object(local_log, "_QuietRotatingHandler", side_effect=OSError("full disk")):
            local_log.log_failure("BLE scan", RuntimeError())

    def test_rotation_failure_does_not_escape_or_print(self):
        with patch.object(local_log._QuietRotatingHandler, "shouldRollover", side_effect=OSError()), \
             redirect_stderr(io.StringIO()) as stderr:
            local_log.log_failure("BLE scan", RuntimeError())
        self.assertEqual(stderr.getvalue(), "")

    def test_failed_logging_attempts_are_also_throttled(self):
        with patch.object(local_log.Path, "mkdir", side_effect=PermissionError()) as mkdir:
            for _ in range(20):
                local_log.log_failure("BLE battery read", RuntimeError())
        self.assertEqual(mkdir.call_count, 1)


class ErrorReportingTests(unittest.TestCase):
    def test_windows_error_is_logged_and_ble_results_survive(self):
        with patch.object(gearpulse.sys, "platform", "win32"), patch.object(
            gearpulse, "_read_batteries_windows", side_effect=OSError("Windows failed")
        ), patch.object(ble_scanner, "scan_ble_devices_sync", return_value=[
            ("AA:BB", "Headphones", 50),
        ]), patch.object(gearpulse, "log_failure", create=True) as log:
            result = gearpulse.read_batteries(include_nearby=True)
        self.assertEqual(result["AABB"], ("Headphones", 50, "headset"))
        self.assertEqual(log.call_args.args[0], "Windows battery reader")
        self.assertIsInstance(log.call_args.args[1], OSError)

    def test_scan_error_is_logged_and_windows_results_survive(self):
        devices = {"AABB": ("Headphones", 50, "headset")}
        with patch.object(gearpulse.sys, "platform", "win32"), patch.object(
            gearpulse, "_read_batteries_windows", return_value=devices
        ), patch.object(ble_scanner, "scan_ble_devices_sync", side_effect=RuntimeError()), \
             patch.object(gearpulse, "log_failure", create=True) as log:
            self.assertEqual(gearpulse.read_batteries(include_nearby=True), devices)
        self.assertEqual(log.call_args.args[0], "BLE scan")

    def test_scan_error_without_windows_devices_still_propagates(self):
        with patch.object(gearpulse.sys, "platform", "win32"), patch.object(
            gearpulse, "_read_batteries_windows", return_value={}
        ), patch.object(ble_scanner, "scan_ble_devices_sync", side_effect=RuntimeError()), \
             patch.object(gearpulse, "log_failure", create=True) as log:
            with self.assertRaises(RuntimeError):
                gearpulse.read_batteries(include_nearby=True)
        log.assert_called_once()

    def test_worker_error_is_logged_and_status_fallback_remains(self):
        app = Mock()
        with patch.object(gearpulse, "refresh_devices", side_effect=RuntimeError()), \
             patch.object(gearpulse, "stop_requested") as stop, \
             patch.object(gearpulse, "refresh_requested"), \
             patch.object(gearpulse, "log_failure", create=True) as log:
            stop.is_set.side_effect = [False, True]
            gearpulse.background_worker(app)
        log.assert_called_once()
        self.assertEqual(log.call_args.args[0], "Background refresh")
        app.update.assert_called_once_with({}, status="Battery information unavailable")


class GattErrorReportingTests(unittest.IsolatedAsyncioTestCase):
    async def test_expected_gatt_failure_returns_none_and_reports_shared_operation(self):
        with patch.object(ble_scanner, "BleakClient", side_effect=RuntimeError("missing service")), \
             patch.object(ble_scanner, "log_failure", create=True) as log:
            result = await ble_scanner.read_battery_level(object(), asyncio.Semaphore(1))
        self.assertIsNone(result)
        self.assertEqual(log.call_args.args[0], "BLE battery read")

    async def test_cancellation_is_not_logged_or_swallowed(self):
        with patch.object(ble_scanner, "BleakClient", side_effect=asyncio.CancelledError()), \
             patch.object(ble_scanner, "log_failure", create=True) as log:
            with self.assertRaises(asyncio.CancelledError):
                await ble_scanner.read_battery_level(object(), asyncio.Semaphore(1))
        log.assert_not_called()
