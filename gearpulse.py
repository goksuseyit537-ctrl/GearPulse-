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


def device_kind(device_name: str, metadata: str = "") -> str:
    """Classify a Bluetooth device for its own tray icon."""
    name = f"{device_name} {metadata}".casefold()

    controller_terms = (
        "controller", "gamepad", "game pad", "game controller", "joystick",
        "xbox", "dualsense", "dualshock", "playstation", "nintendo",
        "joy-con", "joycon", "8bitdo", "steam controller", "stadia",
        "gamesir", "game sir", "scuf", "backbone", "powera", "pro controller",
        "razer wolverine", "razer kishi",
    )
    headset_terms = (
        "headset", "headphone", "earbud", "earphone", "airpods", "buds",
        "hands-free", "quietcomfort", "arctis", "hyperx", "jabra", "beats",
        "soundcore", "wh-", "wf-", "bose", "sennheiser", "steelseries",
        "jbl", "galaxy buds", "turtle beach", "audio headset",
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
        # Windows does not expose every headset battery on a BTH* instance.
        # Some vendors publish it on a related System/SWD device node instead.
        # Read the battery property from all present nodes and keep only nodes
        # that actually expose a valid 0-100 battery value.
        if not device_id:
            continue

        node = wintypes.DWORD(0)
        result = cfg.CM_Locate_DevNodeW(ctypes.byref(node), device_id, 0)
        if result != 0:
            continue

        battery_raw, battery_type = get_property(node.value, battery_key)
        if not battery_raw:
            continue

        # DEVPKEY_Device_BatteryLevel is normally DEVPROP_TYPE_BYTE (0x03).
        # Accept UINT32 (0x07) too for drivers that expose the same value that way.
        if battery_type == 0x03 and len(battery_raw) >= 1:
            level = battery_raw[0]
        elif battery_type == 0x07 and len(battery_raw) >= 4:
            level = struct.unpack_from("<I", battery_raw)[0]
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
                        display_name,
                        str(info.get("device_minorType", "")),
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


def make_device_icon(level: Optional[int], kind: str) -> Image.Image:
    """Draw a separate controller, headset, or generic icon with its charge color."""
    image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    if level is None:
        color = (148, 163, 184, 255)
    else:
        color = battery_color(max(0, min(100, int(level))))

    white = (245, 248, 252, 255)
    dark = (25, 31, 40, 255)

    if kind == "controller":
        # Gamepad silhouette with a D-pad on the left and two action buttons.
        draw.rounded_rectangle((4, 7, 28, 23), radius=6, fill=dark, outline=white, width=2)
        draw.line((8, 15, 15, 15), fill=white, width=2)
        draw.line((11, 12, 11, 18), fill=white, width=2)
        draw.ellipse((19, 11, 22, 14), fill=white)
        draw.ellipse((23, 15, 26, 18), fill=white)
    elif kind == "headset":
        # Over-ear headset silhouette with clearly separated ear cups.
        draw.arc((5, 2, 27, 27), start=180, end=360, fill=white, width=3)
        draw.rounded_rectangle((3, 13, 10, 25), radius=3, fill=white)
        draw.rounded_rectangle((22, 13, 29, 25), radius=3, fill=white)
        draw.rounded_rectangle((5, 15, 8, 23), radius=1, fill=dark)
        draw.rounded_rectangle((24, 15, 27, 23), radius=1, fill=dark)
    else:
        # Generic battery for devices that cannot safely be classified.
        draw.rounded_rectangle((3, 7, 26, 24), radius=4, fill=dark, outline=white, width=2)
        draw.rounded_rectangle((27, 12, 30, 19), radius=1, fill=white)

    # A tiny colored charge bar stays legible at Windows' 16px tray size.
    draw.rounded_rectangle((6, 27, 26, 30), radius=1, fill=(52, 60, 72, 255))
    if level is not None:
        clamped = max(0, min(100, int(level)))
        fill_width = round(19 * clamped / 100)
        if fill_width:
            draw.rounded_rectangle((7, 28, 6 + fill_width, 29), radius=1, fill=color)
    else:
        draw.rounded_rectangle((14, 28, 18, 29), radius=1, fill=color)

    return image


def device_icon_key(name: str, kind: str) -> str:
    """Create a stable unique key for each connected Bluetooth device."""
    return f"{kind}:{name.casefold().strip()}"


def format_device_tooltip(name: str, level: Optional[int], kind: str, status: Optional[str] = None) -> str:
    """Build the hover text for one device's tray icon."""
    labels = {"controller": "Controller", "headset": "Headset", "other": "Bluetooth device"}
    if status:
        return f"{APP_NAME} - {status}"[:127]
    if level is None:
        return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name}"[:127]
    return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name} - {level}%"[:127]


class TrayApp:
    """Own one separate Windows tray icon per device and one macOS menu-bar icon."""

    def __init__(self) -> None:
        self.icons: Dict[str, pystray.Icon] = {}
        self.single_icon: Optional[pystray.Icon] = None
        self.lock = threading.RLock()

    def _menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem("Refresh all devices", lambda _icon, _item: refresh_requested.set()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit GearPulse", lambda _icon, _item: self.stop()),
        )

    def update(self, devices: DeviceMap, status: Optional[str] = None) -> None:
        """Create/update the correct tray representation for the detected devices."""
        if sys.platform == "darwin":
            # macOS has one native menu-bar application loop. Keep one menu-bar
            # icon there and describe every device in its hover text.
            if self.single_icon is None:
                return
            if status:
                self.single_icon.icon = make_device_icon(None, "other")
                self.single_icon.title = f"{APP_NAME} - {status}"[:127]
            elif not devices:
                self.single_icon.icon = make_device_icon(None, "other")
                self.single_icon.title = f"{APP_NAME} - no battery data found"
            else:
                lowest_name, (lowest_level, lowest_kind) = min(
                    devices.items(), key=lambda item: item[1][0]
                )
                self.single_icon.icon = make_device_icon(lowest_level, lowest_kind)
                rows = [
                    f"{kind.title()}: {name} {level}%"
                    for name, (level, kind) in devices.items()
                ]
                self.single_icon.title = (f"{APP_NAME} | " + " | ".join(rows))[:127]
            return

        # Windows supports independent notification-area icons. Show one icon
        # per connected device so controller and headset are visually distinct.
        desired: Dict[str, Tuple[str, Optional[int], str]] = {}
        if status:
            desired["__status__"] = (status, None, "other")
        elif not devices:
            desired["__status__"] = ("No battery data found", None, "other")
        else:
            for name, (level, kind) in devices.items():
                key = device_icon_key(name, kind)
                desired[key] = (name, level, kind)

        with self.lock:
            for key in list(self.icons):
                if key not in desired:
                    try:
                        self.icons[key].stop()
                    except Exception:
                        pass
                    del self.icons[key]

            for key, (name, level, kind) in desired.items():
                title = format_device_tooltip(
                    name, level, kind, status if key == "__status__" else None
                )
                image = make_device_icon(level, kind)

                if key in self.icons:
                    self.icons[key].icon = image
                    self.icons[key].title = title
                    continue

                identifier = uuid.uuid5(uuid.NAMESPACE_URL, key).hex[:12]
                icon = pystray.Icon(
                    f"gearpulse-{identifier}",
                    image,
                    title,
                    menu=self._menu(),
                )
                self.icons[key] = icon
                # pystray documents that Windows tray loops may run in threads.
                threading.Thread(
                    target=icon.run,
                    name=f"GearPulseTray-{identifier}",
                    daemon=True,
                ).start()

    def notify_low_battery(self, name: str, level: int, kind: str) -> None:
        if sys.platform == "darwin":
            icon = self.single_icon
        else:
            key = device_icon_key(name, kind)
            with self.lock:
                icon = self.icons.get(key)
        if icon is not None:
            try:
                icon.notify(f"{name}: {level}%", "GearPulse: low battery")
            except Exception:
                pass

    def stop(self) -> None:
        stop_requested.set()
        refresh_requested.set()
        with self.lock:
            for icon in list(self.icons.values()):
                try:
                    icon.stop()
                except Exception:
                    pass
            self.icons.clear()
        if self.single_icon is not None:
            try:
                self.single_icon.stop()
            except Exception:
                pass

def refresh_devices(app: TrayApp) -> None:
    """Read devices, keep one tray icon per device, and warn on low batteries."""
    global warned_devices
    devices = read_batteries()
    active_keys = {
        device_icon_key(name, kind)
        for name, (_level, kind) in devices.items()
    }
    warned_devices.intersection_update(active_keys)

    app.update(devices)

    for name, (level, kind) in devices.items():
        key = device_icon_key(name, kind)
        if level <= LOW_BATTERY and key not in warned_devices:
            app.notify_low_battery(name, level, kind)
            warned_devices.add(key)
        elif level > LOW_BATTERY:
            warned_devices.discard(key)


def background_worker(app: TrayApp) -> None:
    """Poll Bluetooth devices in the background and refresh their individual icons."""
    while not stop_requested.is_set():
        try:
            refresh_devices(app)
        except Exception:
            # Show a neutral GearPulse status icon rather than keeping stale levels.
            app.update({}, status="Battery information unavailable")

        refresh_requested.wait(REFRESH_SECONDS)
        refresh_requested.clear()


def request_refresh(_icon, _item) -> None:
    refresh_requested.set()


def quit_app(_icon, _item) -> None:
    stop_requested.set()
    refresh_requested.set()

def main() -> None:
    """Start individual device icons directly in the notification area/menu bar."""
    app = TrayApp()

    if sys.platform == "darwin":
        app.single_icon = pystray.Icon(
            "gearpulse",
            make_device_icon(None, "other"),
            f"{APP_NAME} - starting",
            menu=app._menu(),
        )

    worker = threading.Thread(
        target=background_worker,
        args=(app,),
        name="GearPulseBatteryPoller",
        daemon=True,
    )
    worker.start()

    try:
        if sys.platform == "darwin" and app.single_icon is not None:
            # macOS requires pystray's application loop on the main thread.
            app.single_icon.run()
        else:
            # Each Windows device icon owns its own native tray loop.
            while not stop_requested.wait(0.5):
                pass
    finally:
        app.stop()
        worker.join(timeout=2)


if __name__ == "__main__":
    main()
