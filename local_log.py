"""Best-effort, size-limited diagnostics kept only on this computer."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import threading
import time


_MAX_BYTES = 128 * 1024
_BACKUP_COUNT = 2
_REPEAT_SECONDS = 300
_lock = threading.Lock()
_last_written: dict[str, float] = {}


class _QuietRotatingHandler(RotatingFileHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        # Logging must not print errors or interrupt a windowless tray app.
        pass


def _log_path() -> Path:
    root = os.environ.get("LOCALAPPDATA")
    base = Path(root) if root else Path.home() / "AppData" / "Local"
    return base / "GearPulse" / "gearpulse.log"


def log_failure(operation: str, error: Exception) -> None:
    """Record a failure without exposing device data or affecting the caller.

    Callers supply a fixed operation name, never device names or addresses.
    Each operation is recorded at most once per five minutes, including failed
    writes. A shared operation for optional GATT reads avoids per-device noise.
    """
    try:
        with _lock:
            now = time.monotonic()
            previous = _last_written.get(operation)
            if previous is not None and now - previous < _REPEAT_SECONDS:
                return
            _last_written[operation] = now

            path = _log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = _QuietRotatingHandler(
                path, maxBytes=_MAX_BYTES, backupCount=_BACKUP_COUNT,
                encoding="utf-8",
            )
            try:
                handler.setFormatter(logging.Formatter(
                    "%(asctime)s %(levelname)s %(message)s"
                ))
                # Exception text/tracebacks can contain Bluetooth addresses or
                # device names. Keep only the exception class, the numeric
                # Windows error code and fixed context.
                code = getattr(error, "winerror", None)
                reason = type(error).__name__
                if isinstance(code, int):
                    reason += f" (Windows error {code & 0xFFFFFFFF:#x})"
                record = logging.LogRecord(
                    "gearpulse", logging.ERROR, "", 0,
                    "%s: %s", (operation, reason), None,
                )
                handler.emit(record)
            finally:
                handler.close()
    except Exception:
        # Read-only folders, full disks, rotation failures, etc. are harmless.
        pass
