"""User preferences and current-session readings. Only preferences go to disk."""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
from time import monotonic, strftime

from local_log import log_failure

VERSION = "6.0.1"
LIMITS = (10, 15, 20, 25, 30, 40, 50)
HOUR = 3600


class Preferences:
    def __init__(self):
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        self.path = Path(base) / "GearPulse" / "preferences.json"
        self.threshold = 20
        self.show_at_launch = True
        self.saved = True
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                limit = data.get("threshold")
                if type(limit) is int and limit in LIMITS:
                    self.threshold = limit
                self.show_at_launch = data.get("show_at_launch") is not False
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            log_failure("Load preferences", error)

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps({
                "threshold": self.threshold,
                "show_at_launch": self.show_at_launch,
            }), encoding="utf-8")
            temp.replace(self.path)
            self.saved = True
        except OSError as error:
            self.saved = False
            log_failure("Save preferences", error)


class Session:
    """The worker updates this under the tray lock. The UI gets immutable snapshots."""

    def __init__(self):
        self.history = {}
        self.updated = None
        self.revision = 0

    def record(self, devices):
        now = monotonic()
        for key, series in list(self.history.items()):
            while series and series[0][0] < now - HOUR:
                series.popleft()
            if not series:
                del self.history[key]
        for key, (_, level, _) in devices.items():
            if level is None:
                continue
            series = self.history.setdefault(key, deque(maxlen=360))
            if series and now - series[-1][0] < 5:
                series.pop()
            series.append((now, level))
        self.updated = strftime("%H:%M:%S")
        self.revision += 1

    def readings(self, key):
        return tuple(self.history.get(key, ()))
