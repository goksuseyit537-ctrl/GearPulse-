"""GearPulse: a tiny Bluetooth battery indicator for the system tray/menu bar.

There is intentionally no dashboard or normal application window. The app
runs quietly in the notification area (Windows) or menu bar (macOS).
"""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import threading
import uuid
from typing import Dict, Optional, Tuple

import pystray
from PIL import Image, ImageDraw, ImageFont


APP_NAME = "GearPulse"
REFRESH_SECONDS = 120
LOW_BATTERY = 20

# Device name -> (battery percentage, detected device type)
DeviceMap = Dict[str, Tuple[int, str]]

stop_requested = threading.Event()
refresh_requested = threading.Event()
warned_devices: set[str] = set()


def device_kind(device_name: str) -> str:
    """Best-effort device category detection based on its display name."""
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
    """Read battery properties using the Windows Configuration Manager API."""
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

        # DEVPROP_TYPE_UINT32 = 0x07; byte-valued properties use the first byte.
        if battery_type == 0x07 and len(battery_raw) >= 4:
            level = struct.unpack_from("<I", battery_raw)[0]
        else:
            level = battery_raw[0]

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
        if name in devices:
            level = min(level, devices[name][0])
        devices[name] = (int(level), kind)

    return devices


def _read_batteries_macos() -> DeviceMap:
    """Read battery levels exposed by macOS System Profiler."""
    result = subprocess.run(
        ["system_profiler", "SPBluetoothDataType", "-json"],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("macOS could not read Bluetooth battery information.")

    try:
        report = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as error:
        raise RuntimeError("macOS returned unreadable Bluetooth information.") from error

    devices: DeviceMap = {}
    for section in report.get("SPBluetoothDataType", []):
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
    """Read supported Bluetooth battery levels for this operating system."""
    if sys.platform == "win32":
        return _read_batteries_windows()
    if sys.platform == "darwin":
        return _read_batteries_macos()
    raise RuntimeError("GearPulse supports Windows and macOS only.")


def battery_color(level: int) -> tuple[int, int, int, int]:
    """Return the color used for the current battery range."""
    if level <= LOW_BATTERY:
        return (239, 68, 68, 255)       # red
    if level <= 50:
        return (245, 158, 11, 255)      # orange
    return (34, 197, 94, 255)           # green


def _load_font(size: int) -> ImageFont.ImageFont:
    """Load a bold system font without adding a separate font dependency."""
    candidates = (
        "C:/Windows/Fonts/arialbd.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow versions before sized default fonts
        return ImageFont.load_default()


def make_tray_icon(level: Optional[int] = None) -> Image.Image:
    """Draw a colored battery gauge and percentage for the system tray."""
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    safe_level: Optional[int]
    if level is None:
        safe_level = None
        label = "--"
        color = (156, 163, 175, 255)  # neutral gray when no reading is available
    else:
        safe_level = max(0, min(100, int(level)))
        label = f"{safe_level}%"
        color = battery_color(safe_level)

    # Battery outline and terminal. The colored fill communicates the level
    # even when Windows scales the icon down to a small notification-area size.
    outline = (235, 239, 245, 255)
    interior = (42, 48, 59, 255)
    draw.rounded_rectangle((7, 7, 54, 38), radius=5, outline=outline, width=3)
    draw.rounded_rectangle((55, 16, 60, 29), radius=2, fill=outline)
    draw.rounded_rectangle((11, 11, 50, 34), radius=3, fill=interior)

    if safe_level is not None and safe_level > 0:
        fill_width = max(1, round(37 * safe_level / 100))
        draw.rounded_rectangle(
            (13, 13, 13 + fill_width, 32),
            radius=2,
            fill=color,
        )

    # Keep the exact percentage visible in larger/high-DPI tray renderings.
    font_size = 19 if len(label) >= 4 else 23
    font = _load_font(font_size)
    bounds = draw.textbbox((0, 0), label, font=font, stroke_width=0)
    text_width = bounds[2] - bounds[0]
    text_height = bounds[3] - bounds[1]
    text_x = (64 - text_width) / 2 - bounds[0]
    text_y = 51 - text_height / 2 - bounds[1]
    draw.text(
        (text_x, text_y),
        label,
        font=font,
        fill=color,
        stroke_width=2,
        stroke_fill=(20, 24, 32, 230),
    )
    return image

def format_tooltip(devices: DeviceMap) -> str:
    """Show every detected device and level when the user hovers the icon."""
    if not devices:
        return f"{APP_NAME} - no battery data found"

    symbols = {"controller": "Controller", "headset": "Headset", "other": "Device"}
    rows = [f"{symbols.get(kind, 'Device')} {name}: {level}%"
            for name, (level, kind) in devices.items()]
    return (APP_NAME + " | " + " | ".join(rows))[:127]


def refresh_devices(icon: pystray.Icon) -> None:
    """Read devices once and update the tray icon/tooltip."""
    global warned_devices
    devices = read_batteries()
    current_names = set(devices)
    warned_devices.intersection_update(current_names)

    for name, (level, _kind) in devices.items():
        if level <= LOW_BATTERY and name not in warned_devices:
            try:
                icon.notify(f"{name}: {level}%", "GearPulse: low battery")
            except Exception:
                pass
            warned_devices.add(name)
        elif level > LOW_BATTERY:
            warned_devices.discard(name)

    if devices:
        _name, (lowest_level, _lowest_kind) = min(
            devices.items(), key=lambda item: item[1][0]
        )
        icon.icon = make_tray_icon(lowest_level)
    else:
        icon.icon = make_tray_icon()

    icon.title = format_tooltip(devices)


def background_worker(icon: pystray.Icon) -> None:
    """Poll in one small worker thread, then sleep until refresh is needed."""
    while not stop_requested.is_set():
        try:
            refresh_devices(icon)
        except Exception:
            # Keep the tray icon quiet and avoid showing a console/error window.
            icon.title = f"{APP_NAME} - battery information unavailable"

        # Sleep most of the time; the tray menu can wake the worker immediately.
        refresh_requested.wait(REFRESH_SECONDS)
        refresh_requested.clear()


def request_refresh(_icon, _item) -> None:
    refresh_requested.set()


def quit_app(icon: pystray.Icon, _item) -> None:
    stop_requested.set()
    refresh_requested.set()
    icon.stop()


def main() -> None:
    """Start GearPulse directly in the system tray; no window is created."""
    menu = pystray.Menu(
        pystray.MenuItem("Refresh now", request_refresh),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit GearPulse", quit_app),
    )
    icon = pystray.Icon(
        "gearpulse",
        make_tray_icon(),
        f"{APP_NAME} - starting",
        menu=menu,
    )

    worker = threading.Thread(
        target=background_worker,
        args=(icon,),
        name="GearPulseBatteryPoller",
        daemon=True,
    )
    worker.start()

    try:
        # pystray owns the native tray/menu-bar event loop on the main thread.
        icon.run()
    finally:
        stop_requested.set()
        refresh_requested.set()
        worker.join(timeout=2)


if __name__ == "__main__":
    main()
