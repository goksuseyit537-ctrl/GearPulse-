import ctypes
import os
import subprocess
import sys
import unittest
import uuid
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import gearpulse


class StartupTests(unittest.TestCase):
    def test_second_start_does_not_create_tray_or_worker(self):
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(
                gearpulse, "_single_instance_windows",
                return_value=nullcontext(False), create=True,
            ),
            patch.object(gearpulse, "TrayApp") as tray,
            patch.object(gearpulse.threading, "Thread") as thread,
            patch.object(gearpulse.stop_requested, "wait", return_value=True),
        ):
            gearpulse.main()
        tray.assert_not_called()
        thread.assert_not_called()

    def test_first_start_keeps_guard_until_worker_stops(self):
        events = []
        guard = MagicMock()
        guard.__enter__.return_value = True
        guard.__exit__.side_effect = lambda *_: events.append("released")
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_single_instance_windows", return_value=guard),
            patch.object(gearpulse, "TrayApp") as tray,
            patch.object(gearpulse.threading, "Thread") as thread,
            patch.object(gearpulse.stop_requested, "wait", return_value=True),
        ):
            tray.return_value.stop.side_effect = lambda: events.append("stopped")
            thread.return_value.join.side_effect = lambda **_: events.append("joined")
            gearpulse.main()
        thread.return_value.start.assert_called_once_with()
        self.assertEqual(events, ["stopped", "joined", "released"])

    def test_guard_released_when_tray_creation_fails(self):
        guard = MagicMock()
        guard.__enter__.return_value = True
        with (
            patch.object(gearpulse.sys, "platform", "win32"),
            patch.object(gearpulse, "_single_instance_windows", return_value=guard),
            patch.object(gearpulse, "TrayApp", side_effect=RuntimeError("tray failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "tray failed"):
                gearpulse.main()
        guard.__exit__.assert_called_once()


class InstanceGuardTests(unittest.TestCase):
    def setUp(self):
        self.kernel = MagicMock()
        # A value above 32 bits catches accidental truncation in adapter expectations.
        self.kernel.CreateMutexW.return_value = 0x123456789
        patches = [
            patch.object(ctypes, "WinDLL", return_value=self.kernel, create=True),
            patch.object(ctypes, "set_last_error", create=True),
            patch.object(ctypes, "get_last_error", return_value=0, create=True),
            patch.object(
                ctypes, "WinError", side_effect=lambda code: OSError(code, "mutex"),
                create=True,
            ),
        ]
        self.mocks = [self.enterContext(p) for p in patches]

    def test_first_instance_holds_handle_and_closes_on_exit(self):
        with gearpulse._single_instance_windows() as acquired:
            self.assertTrue(acquired)
            self.kernel.CloseHandle.assert_not_called()
        self.kernel.CloseHandle.assert_called_once_with(0x123456789)
        self.kernel.CreateMutexW.assert_called_once_with(
            None, False, r"Local\GearPulse.SingleInstance",
        )
        from ctypes import wintypes
        self.assertIs(self.kernel.CreateMutexW.restype, wintypes.HANDLE)
        self.assertEqual(self.kernel.CloseHandle.argtypes, [wintypes.HANDLE])

    def test_existing_instance_returns_false_and_closes_own_handle(self):
        self.mocks[2].return_value = 183  # ERROR_ALREADY_EXISTS
        with gearpulse._single_instance_windows() as acquired:
            self.assertFalse(acquired)
        self.kernel.CloseHandle.assert_called_once_with(0x123456789)

    def test_create_failure_is_not_treated_as_another_instance(self):
        self.kernel.CreateMutexW.return_value = None
        self.mocks[2].return_value = 5  # ERROR_ACCESS_DENIED
        with self.assertRaises(OSError):
            with gearpulse._single_instance_windows():
                self.fail("must not start without a guard")
        self.kernel.CloseHandle.assert_not_called()

    def test_handle_is_closed_when_app_raises(self):
        with self.assertRaisesRegex(RuntimeError, "app failed"):
            with gearpulse._single_instance_windows():
                raise RuntimeError("app failed")
        self.kernel.CloseHandle.assert_called_once_with(0x123456789)


@unittest.skipUnless(sys.platform == "win32", "requires real Windows named mutexes")
class WindowsProcessTests(unittest.TestCase):
    def test_other_process_exits_and_restart_works_after_crash(self):
        name = rf"Local\GearPulse.Test.{uuid.uuid4().hex}"
        code = (
            "import sys, gearpulse\n"
            f"gearpulse._INSTANCE_MUTEX_NAME = {name!r}\n"
            "with gearpulse._single_instance_windows() as acquired:\n"
            "    print(int(acquired), flush=True)\n"
            "    if acquired and len(sys.argv) > 1:\n"
            "        sys.stdin.read()\n"
        )
        env = dict(os.environ, PYSTRAY_BACKEND="dummy")
        holder = subprocess.Popen(
            [sys.executable, "-u", "-c", code, "hold"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env,
        )
        try:
            # Wait for readiness without an unbounded readline.
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                ready = pool.submit(holder.stdout.readline)
                try:
                    self.assertEqual(ready.result(timeout=15).strip(), "1")
                except BaseException:
                    holder.kill()
                    raise
            duplicate = subprocess.run(
                [sys.executable, "-c", code], capture_output=True,
                text=True, env=env, timeout=15, check=True,
            )
            self.assertEqual(duplicate.stdout.strip(), "0")
            holder.kill()
            holder.communicate(timeout=15)
            restarted = subprocess.run(
                [sys.executable, "-c", code], capture_output=True,
                text=True, env=env, timeout=15, check=True,
            )
            self.assertEqual(restarted.stdout.strip(), "1")
            after_clean_exit = subprocess.run(
                [sys.executable, "-c", code], capture_output=True,
                text=True, env=env, timeout=15, check=True,
            )
            self.assertEqual(after_clean_exit.stdout.strip(), "1")
        finally:
            if holder.poll() is None:
                holder.kill()
            holder.communicate(timeout=15)


if __name__ == "__main__":
    unittest.main()
