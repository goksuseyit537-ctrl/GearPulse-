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
DeviceMap = Dict[str, Tuple[Optional[int], str]]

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
    phone_terms = (
        "phone", "mobile", "smartphone", "iphone", "android", "pixel",
        "galaxy", "oneplus", "xiaomi", "huawei", "motorola",
    )

    if any(term in name for term in controller_terms):
        return "controller"
    if any(term in name for term in headset_terms):
        return "headset"
    if any(term in name for term in phone_terms):
        return "phone"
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
        # The Configuration Manager list above contains all present device
        # nodes. Restrict it to Bluetooth nodes so unrelated USB/system devices
        # are not incorrectly shown as Bluetooth discoveries.
        if not device_id.upper().startswith(("BTHENUM\\", "BTHLE\\", "BTH\\")):
            continue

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

        # Keep every present device, even when Windows does not publish a
        # battery property for it. The battery level is optional metadata.
        name_raw, _ = get_property(node.value, friendly_name_key)
        if name_raw:
            name = name_raw.decode("utf-16-le", errors="replace").rstrip("\0").strip()
        else:
            name = "Bluetooth device"
        name = name.replace("Hands-Free HF", "").replace("Hands-Free AG", "").strip()
        if not name:
            name = "Bluetooth device"

        kind = device_kind(name)
        battery_raw, battery_type = get_property(node.value, battery_key)
        level: Optional[int] = None
        if battery_raw:
            # DEVPKEY_Device_BatteryLevel is normally DEVPROP_TYPE_BYTE (0x03).
            # Accept UINT32 (0x07) too for drivers that expose the same value that way.
            if battery_type == 0x03 and len(battery_raw) >= 1:
                candidate = battery_raw[0]
            elif battery_type == 0x07 and len(battery_raw) >= 4:
                candidate = struct.unpack_from("<I", battery_raw)[0]
            else:
                candidate = -1
            if 0 <= candidate <= 100:
                level = int(candidate)

        if name in devices:
            previous = devices[name][0]
            if level is None:
                level = previous
            elif previous is not None:
                level = min(level, previous)
        devices[name] = (level, kind)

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

                display_name = str(name).strip() or "Bluetooth device"
                kind = device_kind(
                    display_name,
                    str(info.get("device_minorType", "")),
                )
                level = min(levels) if levels else None
                previous = devices.get(display_name)
                if previous and previous[0] is not None and level is not None:
                    level = min(previous[0], level)
                elif previous and level is None:
                    level = previous[0]
                devices[display_name] = (level, kind)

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
    """Render a crisp 64px tray icon using 4x supersampling."""
    scale = 4
    image = Image.new("RGBA", (64 * scale, 64 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    color = (148, 163, 184, 255) if level is None else battery_color(max(0, min(100, int(level))))
    white = (248, 250, 252, 255)
    dark = (15, 23, 42, 255)
    p = lambda n: n * scale

    if kind == "controller":
        draw.rounded_rectangle((p(5), p(12), p(59), p(45)), radius=p(12), fill=dark, outline=white, width=p(3))
        draw.rounded_rectangle((p(12), p(24), p(28), p(28)), radius=p(2), fill=white)
        draw.rounded_rectangle((p(18), p(18), p(22), p(34)), radius=p(2), fill=white)
        draw.ellipse((p(39), p(21), p(46), p(28)), fill=color)
        draw.ellipse((p(48), p(30), p(55), p(37)), fill=color)
    elif kind == "headset":
        draw.arc((p(10), p(3), p(54), p(52)), start=180, end=360, fill=white, width=p(5))
        draw.rounded_rectangle((p(5), p(27), p(17), p(49)), radius=p(4), fill=color, outline=white, width=p(2))
        draw.rounded_rectangle((p(47), p(27), p(59), p(49)), radius=p(4), fill=color, outline=white, width=p(2))
    else:
        draw.rounded_rectangle((p(5), p(13), p(55), p(47)), radius=p(7), fill=dark, outline=white, width=p(3))
        draw.rounded_rectangle((p(56), p(23), p(62), p(37)), radius=p(2), fill=white)
        left, top, bottom, right = p(11), p(19), p(41), p(49)
        draw.rounded_rectangle((left, top, right, bottom), radius=p(3), fill=(51, 65, 85, 255))
        if level is not None:
            fill_right = left + int((right - left) * max(0, min(100, int(level))) / 100)
            if fill_right > left:
                draw.rounded_rectangle((left, top, fill_right, bottom), radius=p(3), fill=color)

    # A separate charge bar stays recognizable even in the 16px taskbar icon.
    draw.rounded_rectangle((p(10), p(53), p(54), p(61)), radius=p(3), fill=(51, 65, 85, 255))
    if level is None:
        draw.rounded_rectangle((p(27), p(54), p(37), p(60)), radius=p(2), fill=color)
    else:
        right = p(10) + int(p(44) * max(0, min(100, int(level))) / 100)
        if right > p(10):
            draw.rounded_rectangle((p(10), p(53), right, p(61)), radius=p(3), fill=color)

    if level is not None:
        value = str(max(0, min(100, int(level))))
        font_size = 30
        font = _load_font(font_size * scale)
        while font_size > 16:
            bounds = draw.textbbox((0, 0), value, font=font, stroke_width=p(1))
            if bounds[2] - bounds[0] <= p(52) and bounds[3] - bounds[1] <= p(28):
                break
            font_size -= 1
            font = _load_font(font_size * scale)
        draw.text(
            (p(32), p(30)),
            value,
            font=font,
            fill=white,
            anchor="mm",
            stroke_width=p(1),
            stroke_fill=dark,
        )

    return image.resize((64, 64), Image.Resampling.LANCZOS)

def device_icon_key(name: str, kind: str) -> str:
    """Create a stable unique key for each connected Bluetooth device."""
    return f"{kind}:{name.casefold().strip()}"


def format_device_tooltip(name: str, level: Optional[int], kind: str, status: Optional[str] = None) -> str:
    """Build the hover text for one device's tray icon."""
    labels = {"controller": "Controller", "headset": "Headset", "phone": "Phone", "other": "Bluetooth device"}
    if status:
        return f"{APP_NAME} - {status}"[:127]
    if level is None:
        return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name} - no battery value"[:127]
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
                with_battery = [
                    item for item in devices.items() if item[1][0] is not None
                ]
                if with_battery:
                    _lowest_name, (lowest_level, lowest_kind) = min(
                        with_battery, key=lambda item: item[1][0]
                    )
                    self.single_icon.icon = make_device_icon(lowest_level, lowest_kind)
                else:
                    self.single_icon.icon = make_device_icon(None, "other")
                count = len(devices)
                battery_count = len(with_battery)
                rows = [
                    f"{kind.title()}: {name} {level}%" if level is not None
                    else f"{kind.title()}: {name} (no battery value)"
                    for name, (level, kind) in devices.items()
                ]
                summary = f"{count} devices, {battery_count} with battery"
                self.single_icon.title = (f"{APP_NAME} | {summary} | " + " | ".join(rows))[:127]
            return

        # Windows supports independent notification-area icons. Show one icon
        # per connected device so controller and headset are visually distinct.
        desired: Dict[str, Tuple[str, Optional[int], str]] = {}
        if status:
            desired["__status__"] = (status, None, "other")
        elif not devices:
            desired["__status__"] = ("No battery data found", None, "other")
        else:
            count = len(devices)
            battery_count = sum(level is not None for level, _kind in devices.values())
            for name, (level, kind) in devices.items():
                key = device_icon_key(name, kind)
                desired[key] = (f"{name} ({count} devices; {battery_count} with battery)", level, kind)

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
        if level is not None and level <= LOW_BATTERY and key not in warned_devices:
            app.notify_low_battery(name, level, kind)
            warned_devices.add(key)
        elif level is not None and level > LOW_BATTERY:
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
