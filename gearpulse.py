"""GearPulse: a lightweight Bluetooth battery monitor for Windows and macOS."""

from __future__ import annotations

import json
import queue
import struct
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Dict, Optional, Tuple

import pystray
import tkinter as tk
from PIL import Image, ImageDraw


APP_NAME = "GearPulse"
REFRESH_SECONDS = 120
LOW_BATTERY = 20

# name -> (percentage, device category)
DeviceMap = Dict[str, Tuple[int, str]]

refresh_requested = threading.Event()
stop_requested = threading.Event()
result_queue: "queue.Queue[tuple[DeviceMap, Optional[str], datetime]]" = queue.Queue()
warned_devices = set()


# ---------------------------------------------------------------------------
# Device discovery
# ---------------------------------------------------------------------------


def device_kind(device_name: str) -> str:
    """Best-effort device category detection based on its displayed name."""
    name = device_name.casefold()

    controller_terms = (
        "controller", "gamepad", "game pad", "xbox", "dualsense", "dualshock",
        "playstation", "nintendo", "joy-con", "joycon", "8bitdo", "steam controller",
    )
    headset_terms = (
        "headset", "headphone", "earbud", "earphone", "airpods", "buds",
        "hands-free", "quietcomfort", "arctis", "hyperx", "jabra", "beats",
        "soundcore", "wh-", "wf-",
    )

    if any(term in name for term in controller_terms):
        return "controller"
    if any(term in name for term in headset_terms):
        return "headset"
    return "other"


def _read_batteries_windows() -> DeviceMap:
    """Read Bluetooth battery properties through Windows Configuration Manager."""
    if sys.platform != "win32":
        raise RuntimeError("The Windows Bluetooth reader can only run on Windows.")

    import ctypes
    from ctypes import wintypes

    class PropertyKey(ctypes.Structure):
        _fields_ = [
            ("fmtid", ctypes.c_ubyte * 16),
            ("pid", wintypes.DWORD),
        ]

    def make_property_key(guid: str, property_id: int) -> PropertyKey:
        return PropertyKey(
            (ctypes.c_ubyte * 16)(*uuid.UUID(guid).bytes_le),
            property_id,
        )

    battery_key = make_property_key("104EA319-6EE2-4701-BD47-8DDBF425BBE5", 2)
    friendly_name_key = make_property_key("a45c254e-df1c-4efd-8020-67d146a850e0", 14)

    cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)
    dword_pointer = ctypes.POINTER(wintypes.DWORD)

    cfg.CM_Get_Device_ID_List_SizeW.argtypes = [
        dword_pointer, wintypes.LPCWSTR, wintypes.DWORD,
    ]
    cfg.CM_Get_Device_ID_List_SizeW.restype = wintypes.DWORD

    cfg.CM_Get_Device_ID_ListW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
    ]
    cfg.CM_Get_Device_ID_ListW.restype = wintypes.DWORD

    cfg.CM_Locate_DevNodeW.argtypes = [
        dword_pointer, wintypes.LPCWSTR, wintypes.DWORD,
    ]
    cfg.CM_Locate_DevNodeW.restype = wintypes.DWORD

    cfg.CM_Get_DevNode_PropertyW.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(PropertyKey),
        dword_pointer,
        ctypes.POINTER(wintypes.BYTE),
        dword_pointer,
        wintypes.DWORD,
    ]
    cfg.CM_Get_DevNode_PropertyW.restype = wintypes.DWORD

    # CR_SUCCESS is zero; CM_GETIDLIST_FILTER_PRESENT is 0x100.
    present_only = 0x100
    required_chars = wintypes.DWORD(0)
    result = cfg.CM_Get_Device_ID_List_SizeW(
        ctypes.byref(required_chars), None, present_only,
    )
    if result != 0 or required_chars.value == 0:
        return {}

    device_ids = ctypes.create_unicode_buffer(required_chars.value)
    result = cfg.CM_Get_Device_ID_ListW(
        None, device_ids, required_chars.value, present_only,
    )
    if result != 0:
        raise OSError(f"Windows could not list devices (code {result}).")

    def get_property(node: int, key: PropertyKey):
        property_type = wintypes.DWORD(0)
        buffer_size = wintypes.DWORD(1024)
        buffer = ctypes.create_string_buffer(buffer_size.value)
        result_code = cfg.CM_Get_DevNode_PropertyW(
            node,
            ctypes.byref(key),
            ctypes.byref(property_type),
            ctypes.cast(buffer, ctypes.POINTER(wintypes.BYTE)),
            ctypes.byref(buffer_size),
            0,
        )
        if result_code != 0:
            return None, None
        return buffer.raw[:buffer_size.value], property_type.value

    devices: DeviceMap = {}
    for device_id in device_ids[:required_chars.value].split("\0"):
        if not device_id or not device_id.upper().startswith("BTH"):
            continue

        node = wintypes.DWORD(0)
        result = cfg.CM_Locate_DevNodeW(ctypes.byref(node), device_id, 0)
        if result != 0:
            continue

        battery_raw, battery_type = get_property(node.value, battery_key)
        if not battery_raw:
            continue

        # DEVPROP_TYPE_BYTE = 0x03; DEVPROP_TYPE_UINT32 = 0x07.
        if battery_type == 0x07 and len(battery_raw) >= 4:
            level = struct.unpack_from("<I", battery_raw)[0]
        elif len(battery_raw) >= 1:
            level = battery_raw[0]
        else:
            continue

        if not 0 <= level <= 100:
            continue

        name_raw, _ = get_property(node.value, friendly_name_key)
        if name_raw:
            name = name_raw.decode("utf-16-le", errors="replace").rstrip("\0").strip()
        else:
            name = "Bluetooth device"

        name = name.replace("Hands-Free HF", "").replace("Hands-Free AG", "").strip()
        if not name:
            name = "Bluetooth device"

        kind = device_kind(name)
        # Some Bluetooth devices expose more than one device node. Keep the
        # lowest reported level for a matching display name.
        if name in devices:
            level = min(level, devices[name][0])
        devices[name] = (int(level), kind)

    return devices


def _read_batteries_macos() -> DeviceMap:
    """Read Bluetooth battery levels reported by macOS System Profiler."""
    result = subprocess.run(
        ["system_profiler", "SPBluetoothDataType", "-json"],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or "macOS could not read Bluetooth information."
        raise RuntimeError(message[:180])

    try:
        report = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as error:
        raise RuntimeError("macOS returned unreadable Bluetooth information.") from error

    devices: DeviceMap = {}
    sections = report.get("SPBluetoothDataType", [])
    for section in sections:
        connected = section.get("device_connected", [])
        if isinstance(connected, dict):
            connected = [connected]

        for entry in connected:
            if not isinstance(entry, dict):
                continue
            for name, info in entry.items():
                if not isinstance(info, dict):
                    continue

                levels = []
                for key, value in info.items():
                    if not key.startswith("device_batteryLevel") or key.endswith("Case"):
                        continue
                    level_text = str(value).strip().rstrip("%")
                    if level_text.isdigit():
                        level = int(level_text)
                        if 0 <= level <= 100:
                            levels.append(level)

                if levels:
                    display_name = str(name).strip() or "Bluetooth device"
                    kind = device_kind(
                        display_name + " " + str(info.get("device_minorType", ""))
                    )
                    devices[display_name] = (min(levels), kind)

    return devices


def read_batteries() -> DeviceMap:
    """Read available Bluetooth battery levels for the current platform."""
    if sys.platform == "win32":
        return _read_batteries_windows()
    if sys.platform == "darwin":
        return _read_batteries_macos()
    raise RuntimeError("GearPulse currently supports Windows and macOS only.")


# ---------------------------------------------------------------------------
# Tray icon and background worker
# ---------------------------------------------------------------------------


def battery_color(level: int) -> str:
    if level <= LOW_BATTERY:
        return "#F87171"
    if level <= 50:
        return "#FBBF24"
    return "#34D399"


def make_tray_icon(level: Optional[int] = None, kind: str = "other") -> Image.Image:
    """Draw a small device symbol and a battery bar for the system tray."""
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    foreground = (135, 145, 160, 255) if sys.platform == "darwin" else (245, 247, 250, 255)
    transparent = (0, 0, 0, 0)

    if kind == "controller":
        draw.rounded_rectangle((7, 9, 57, 37), radius=11, fill=foreground)
        draw.ellipse((3, 20, 23, 45), fill=foreground)
        draw.ellipse((41, 20, 61, 45), fill=foreground)
        draw.rectangle((12, 21, 27, 25), fill=transparent)
        draw.rectangle((17, 16, 22, 30), fill=transparent)
        draw.ellipse((41, 17, 47, 23), fill=transparent)
        draw.ellipse((48, 25, 54, 31), fill=transparent)
    elif kind == "headset":
        draw.arc((10, 2, 54, 52), 180, 360, fill=foreground, width=7)
        draw.rounded_rectangle((6, 22, 20, 47), radius=6, fill=foreground)
        draw.rounded_rectangle((44, 22, 58, 47), radius=6, fill=foreground)
    else:
        draw.rounded_rectangle((17, 5, 47, 46), radius=7, outline=foreground, width=5)

    draw.rounded_rectangle((2, 51, 62, 63), radius=4, fill=(65, 75, 90, 255))
    if level is not None:
        safe_level = max(0, min(100, int(level)))
        fill_width = round(58 * safe_level / 100)
        if fill_width > 0:
            draw.rounded_rectangle(
                (4, 53, 4 + fill_width, 61), radius=2, fill=battery_color(safe_level),
            )
    return image


def background_worker(tray_icon: pystray.Icon) -> None:
    """Poll devices occasionally; the GUI remains responsive while scanning."""
    while not stop_requested.is_set():
        refresh_requested.wait(REFRESH_SECONDS)
        refresh_requested.clear()
        if stop_requested.is_set():
            break

        try:
            devices = read_batteries()
            current_names = set(devices)
            warned_devices.intersection_update(current_names)

            for name, (level, _kind) in devices.items():
                if level <= LOW_BATTERY and name not in warned_devices:
                    try:
                        tray_icon.notify(f"{name}: {level}%", "GearPulse: low battery")
                    except Exception:
                        pass
                    warned_devices.add(name)

            if devices:
                _name, (lowest_level, lowest_kind) = min(
                    devices.items(), key=lambda item: item[1][0]
                )
                tray_icon.icon = make_tray_icon(lowest_level, lowest_kind)
                title_lines = [f"{name[:28]}: {level}%" for name, (level, _) in devices.items()]
                tray_icon.title = ("\n".join(title_lines) or APP_NAME)[:120]
            else:
                tray_icon.icon = make_tray_icon()
                tray_icon.title = "No battery information found"

            result_queue.put((devices, None, datetime.now()))
        except Exception as error:
            tray_icon.title = f"{APP_NAME}: {str(error)}"[:120]
            result_queue.put(({}, str(error), datetime.now()))


# ---------------------------------------------------------------------------
# Dashboard window
# ---------------------------------------------------------------------------


class GearPulseApp:
    BG = "#0B1220"
    PANEL = "#131F32"
    PANEL_ALT = "#18263B"
    TEXT = "#F3F6FB"
    MUTED = "#9AAAC0"
    ACCENT = "#7CE7C2"

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("560x520")
        self.root.minsize(480, 420)
        self.root.configure(bg=self.BG)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.status_var = tk.StringVar(value="Starting GearPulse…")
        self.updated_var = tk.StringVar(value="Waiting for first scan")
        self.device_list = tk.Frame(self.root, bg=self.BG)
        self.tray_icon = pystray.Icon(
            "gearpulse",
            make_tray_icon(),
            APP_NAME,
            menu=pystray.Menu(
                pystray.MenuItem("Open GearPulse", self._tray_open, default=True),
                pystray.MenuItem("Refresh now", self._tray_refresh),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit GearPulse", self._tray_quit),
            ),
        )

        self._build_window()
        try:
            # Run the tray icon beside Tk's own event loop.
            self.tray_icon.run_detached()
        except Exception as error:
            self.status_var.set(f"Tray icon unavailable: {error}")

        self.worker = threading.Thread(
            target=background_worker, args=(self.tray_icon,), daemon=True,
        )
        self.worker.start()
        refresh_requested.set()
        self.root.after(400, self._drain_results)

    def _build_window(self) -> None:
        header = tk.Frame(self.root, bg=self.BG)
        header.pack(fill="x", padx=24, pady=(22, 14))

        tk.Label(
            header, text="GearPulse", font=("Segoe UI", 24, "bold"),
            fg=self.TEXT, bg=self.BG,
        ).pack(anchor="w")
        tk.Label(
            header, text="Your gaming gear. Always charged.",
            font=("Segoe UI", 10), fg=self.MUTED, bg=self.BG,
        ).pack(anchor="w", pady=(2, 0))

        controls = tk.Frame(self.root, bg=self.BG)
        controls.pack(fill="x", padx=24, pady=(0, 12))
        tk.Label(
            controls, text="CONNECTED DEVICES", font=("Segoe UI", 9, "bold"),
            fg=self.MUTED, bg=self.BG,
        ).pack(side="left")
        tk.Button(
            controls, text="Refresh", command=self.request_refresh,
            font=("Segoe UI", 9, "bold"), fg=self.BG, bg=self.ACCENT,
            activebackground="#A5F3D5", activeforeground=self.BG,
            relief="flat", padx=14, pady=6, cursor="hand2",
        ).pack(side="right")

        self.device_list.pack(fill="both", expand=True, padx=24, pady=(0, 10))

        footer = tk.Frame(self.root, bg=self.BG)
        footer.pack(fill="x", padx=24, pady=(0, 18))
        tk.Label(
            footer, textvariable=self.status_var, font=("Segoe UI", 9),
            fg=self.TEXT, bg=self.BG,
        ).pack(anchor="w")
        tk.Label(
            footer, textvariable=self.updated_var, font=("Segoe UI", 8),
            fg=self.MUTED, bg=self.BG,
        ).pack(anchor="w", pady=(3, 0))

    def _draw_devices(self, devices: DeviceMap, error: Optional[str]) -> None:
        for child in self.device_list.winfo_children():
            child.destroy()

        if error:
            message = "Could not read Bluetooth battery information."
            detail = error
        elif not devices:
            message = "No battery levels found yet."
            detail = "Connect a Bluetooth controller or headset, then press Refresh."
        else:
            ordered = sorted(devices.items(), key=lambda item: item[1][0])
            for name, (level, kind) in ordered:
                card = tk.Frame(self.device_list, bg=self.PANEL, padx=14, pady=12)
                card.pack(fill="x", pady=5)

                symbol = {"controller": "🎮", "headset": "🎧"}.get(kind, "🔋")
                top = tk.Frame(card, bg=self.PANEL)
                top.pack(fill="x")
                tk.Label(
                    top, text=symbol, font=("Segoe UI Emoji", 17),
                    fg=self.TEXT, bg=self.PANEL, width=3,
                ).pack(side="left")
                tk.Label(
                    top, text=name[:42], font=("Segoe UI", 10, "bold"),
                    fg=self.TEXT, bg=self.PANEL, anchor="w",
                ).pack(side="left", fill="x", expand=True, padx=(4, 8))
                tk.Label(
                    top, text=f"{level}%", font=("Segoe UI", 11, "bold"),
                    fg=battery_color(level), bg=self.PANEL,
                ).pack(side="right")

                bar = tk.Canvas(
                    card, height=8, bg=self.PANEL, highlightthickness=0,
                    bd=0,
                )
                bar.pack(fill="x", padx=(47, 2), pady=(9, 0))
                bar.update_idletasks()
                width = max(bar.winfo_width(), 100)
                bar.create_rectangle(0, 0, width, 8, fill=self.PANEL_ALT, outline=self.PANEL_ALT)
                fill_width = int(width * max(0, min(100, level)) / 100)
                if fill_width > 0:
                    bar.create_rectangle(
                        0, 0, fill_width, 8,
                        fill=battery_color(level), outline=battery_color(level),
                    )

            self.status_var.set(
                f"{len(devices)} device{'s' if len(devices) != 1 else ''} found"
            )
            return

        message_panel = tk.Frame(self.device_list, bg=self.PANEL, padx=16, pady=20)
        message_panel.pack(fill="x", pady=5)
        tk.Label(
            message_panel, text=message, font=("Segoe UI", 11, "bold"),
            fg=self.TEXT, bg=self.PANEL,
        ).pack(anchor="w")
        tk.Label(
            message_panel, text=detail, font=("Segoe UI", 9),
            fg=self.MUTED, bg=self.PANEL, wraplength=440, justify="left",
        ).pack(anchor="w", pady=(6, 0))
        self.status_var.set("Waiting for supported Bluetooth devices")

    def _drain_results(self) -> None:
        latest = None
        try:
            while True:
                latest = result_queue.get_nowait()
        except queue.Empty:
            pass

        if latest is not None:
            devices, error, checked_at = latest
            self._draw_devices(devices, error)
            self.updated_var.set(f"Last checked: {checked_at.strftime('%H:%M:%S')}")

        if self.root.winfo_exists():
            self.root.after(400, self._drain_results)

    def request_refresh(self) -> None:
        self.status_var.set("Checking connected devices…")
        refresh_requested.set()

    def hide_window(self) -> None:
        self.root.withdraw()

    def _tray_open(self, _icon, _item) -> None:
        self.root.after(0, self.show_window)

    def _tray_refresh(self, _icon, _item) -> None:
        self.root.after(0, self.request_refresh)

    def _tray_quit(self, _icon, _item) -> None:
        self.root.after(0, self.quit_app)

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def quit_app(self) -> None:
        stop_requested.set()
        refresh_requested.set()
        try:
            self.tray_icon.stop()
        except Exception:
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    app = GearPulseApp()
    app.run()


if __name__ == "__main__":
    main()
