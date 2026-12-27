"""GearPulse: a tiny Bluetooth battery indicator for the Windows system tray.

There is intentionally no dashboard or normal application window. The app
runs quietly in the Windows notification area.
"""

from __future__ import annotations

import re
import struct
import sys
import threading
import uuid
from contextlib import contextmanager
from typing import Dict, Optional, Tuple

import pystray
from PIL import Image, ImageDraw, ImageFont

from local_log import log_failure


APP_NAME = "GearPulse"
REFRESH_SECONDS = 30
LOW_BATTERY = 20
_INSTANCE_MUTEX_NAME = r"Local\GearPulse.SingleInstance"

# Normalized Bluetooth identifier -> (display name, battery percentage, device type)
DeviceMap = Dict[str, Tuple[str, Optional[int], str]]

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
        "hands-free", "quietcomfort", "arctis", "hyperx cloud", "jabra", "beats",
        "soundcore", "wh-", "wf-", "bose", "sennheiser",
        "jbl", "galaxy buds", "turtle beach", "audio headset",
    )
    phone_terms = (
        "mobile", "smartphone", "iphone", "android", "pixel",
        "galaxy", "oneplus", "xiaomi", "huawei", "motorola",
    )

    if any(term in name for term in controller_terms):
        return "controller"
    # Explicit input-device terms take precedence over broad audio brands.
    # A brand alone is not enough to infer a mouse, keyboard or headset.
    if re.search(r"\b(mouse|maus)\b", name):
        return "mouse"
    if re.search(r"\b(keyboard|tastatur)\b", name):
        return "keyboard"
    if any(term in name for term in headset_terms):
        return "headset"
    # The standalone word "phone" must not match "microphone".
    if re.search(r"\bphone\b", name) or any(term in name for term in phone_terms):
        return "phone"
    return "other"


def _connected_bluetooth_addresses_windows() -> set[str]:
    """Return addresses Windows currently reports as connected, without scanning."""
    if sys.platform != "win32":
        raise RuntimeError("The Windows Bluetooth reader can only run on Windows.")

    import ctypes
    from ctypes import wintypes

    class RadioParams(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD)]

    class DeviceSearchParams(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("fReturnAuthenticated", wintypes.BOOL),
            ("fReturnRemembered", wintypes.BOOL),
            ("fReturnUnknown", wintypes.BOOL),
            ("fReturnConnected", wintypes.BOOL),
            ("fIssueInquiry", wintypes.BOOL),
            ("cTimeoutMultiplier", wintypes.BYTE),
            ("hRadio", wintypes.HANDLE),
        ]

    class SystemTime(ctypes.Structure):
        _fields_ = [("values", wintypes.WORD * 8)]

    class BluetoothDeviceInfo(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("Address", ctypes.c_ulonglong),
            ("ulClassofDevice", wintypes.DWORD),
            ("fConnected", wintypes.BOOL),
            ("fRemembered", wintypes.BOOL),
            ("fAuthenticated", wintypes.BOOL),
            ("stLastSeen", SystemTime),
            ("stLastUsed", SystemTime),
        ]

    bluetooth = ctypes.WinDLL("BluetoothAPIs", use_last_error=True)
    bluetooth.BluetoothFindFirstRadio.argtypes = [
        ctypes.POINTER(RadioParams), ctypes.POINTER(wintypes.HANDLE),
    ]
    bluetooth.BluetoothFindFirstRadio.restype = wintypes.HANDLE
    bluetooth.BluetoothFindNextRadio.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.HANDLE),
    ]
    bluetooth.BluetoothFindNextRadio.restype = wintypes.BOOL
    bluetooth.BluetoothFindRadioClose.argtypes = [wintypes.HANDLE]
    bluetooth.BluetoothFindRadioClose.restype = wintypes.BOOL
    bluetooth.BluetoothFindFirstDevice.argtypes = [
        ctypes.POINTER(DeviceSearchParams), ctypes.POINTER(BluetoothDeviceInfo),
    ]
    bluetooth.BluetoothFindFirstDevice.restype = wintypes.HANDLE
    bluetooth.BluetoothFindNextDevice.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(BluetoothDeviceInfo),
    ]
    bluetooth.BluetoothFindNextDevice.restype = wintypes.BOOL
    bluetooth.BluetoothFindDeviceClose.argtypes = [wintypes.HANDLE]
    bluetooth.BluetoothFindDeviceClose.restype = wintypes.BOOL

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    radio_params = RadioParams(ctypes.sizeof(RadioParams))
    radio = wintypes.HANDLE()
    radio_search = bluetooth.BluetoothFindFirstRadio(
        ctypes.byref(radio_params), ctypes.byref(radio),
    )
    if not radio_search:
        return set()

    addresses: set[str] = set()
    try:
        while radio.value:
            search_params = DeviceSearchParams(
                ctypes.sizeof(DeviceSearchParams),
                False,
                False,
                False,
                True,
                False,
                0,
                radio,
            )
            device_info = BluetoothDeviceInfo()
            device_info.dwSize = ctypes.sizeof(BluetoothDeviceInfo)
            device_search = bluetooth.BluetoothFindFirstDevice(
                ctypes.byref(search_params), ctypes.byref(device_info),
            )
            if device_search:
                try:
                    while True:
                        if device_info.fConnected:
                            addresses.add(f"{device_info.Address:012X}")
                        device_info.dwSize = ctypes.sizeof(BluetoothDeviceInfo)
                        if not bluetooth.BluetoothFindNextDevice(
                            device_search, ctypes.byref(device_info),
                        ):
                            break
                finally:
                    bluetooth.BluetoothFindDeviceClose(device_search)

            next_radio = wintypes.HANDLE()
            if not bluetooth.BluetoothFindNextRadio(
                radio_search, ctypes.byref(next_radio),
            ):
                kernel32.CloseHandle(radio)
                radio = next_radio
                break
            kernel32.CloseHandle(radio)
            radio = next_radio
    finally:
        if radio.value:
            kernel32.CloseHandle(radio)
        bluetooth.BluetoothFindRadioClose(radio_search)

    return addresses


def _extract_bluetooth_address(device_id: str) -> Optional[str]:
    """Return a Bluetooth hardware address embedded in a Windows PnP ID."""
    match = re.search(r"DEV_([0-9A-F]{12})", device_id, re.IGNORECASE)
    return match.group(1).upper() if match else None


def _is_connected_bluetooth_device(device_id: str, addresses: set[str]) -> bool:
    """Match a Bluetooth PnP node to an address Windows reports as connected."""
    address = _extract_bluetooth_address(device_id)
    return bool(address and address in addresses)


def _read_batteries_windows() -> DeviceMap:
    """Read properties for connected Bluetooth devices using Windows APIs."""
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
    cfg.CM_Get_Parent.argtypes = [
        dword_pointer, wintypes.DWORD, wintypes.DWORD,
    ]
    cfg.CM_Get_Parent.restype = wintypes.DWORD
    cfg.CM_Get_Device_IDW.argtypes = [
        wintypes.DWORD, wintypes.LPWSTR, wintypes.ULONG, wintypes.DWORD,
    ]
    cfg.CM_Get_Device_IDW.restype = wintypes.DWORD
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

    def get_device_chain(node: int, device_id: str) -> list[tuple[int, str]]:
        chain = []
        for _ in range(8):
            chain.append((node, device_id))
            parent = wintypes.DWORD(0)
            if cfg.CM_Get_Parent(ctypes.byref(parent), node, 0) != 0:
                break
            node = parent.value
            parent_id = ctypes.create_unicode_buffer(512)
            if cfg.CM_Get_Device_IDW(node, parent_id, len(parent_id), 0) != 0:
                break
            device_id = parent_id.value
        return chain

    devices: DeviceMap = {}
    connected_addresses = _connected_bluetooth_addresses_windows()

    for device_id in device_ids[:required_chars.value].split("\0"):
        # Configuration Manager includes present but disconnected paired devices.
        # Match Bluetooth PnP nodes against Windows' live connection state.
        if not device_id.upper().startswith(("BTHENUM\\", "BTHLE\\", "BTH\\")):
            continue

        node = wintypes.DWORD(0)
        result = cfg.CM_Locate_DevNodeW(ctypes.byref(node), device_id, 0)
        if result != 0:
            continue
        chain = get_device_chain(node.value, device_id)
        if not any(
            _is_connected_bluetooth_device(parent_id, connected_addresses)
            for _parent_node, parent_id in chain
        ):
            continue

        address = next(
            (
                candidate
                for _parent_node, parent_id in chain
                if (candidate := _extract_bluetooth_address(parent_id)) is not None
            ),
            None,
        )
        if address is None:
            continue

        # Bluetooth service nodes may not carry the friendly name or battery
        # property; Windows often exposes those on an ancestor device node.
        name = "Bluetooth device"
        level: Optional[int] = None
        for parent_node, _parent_id in chain:
            name_raw, _ = get_property(parent_node, friendly_name_key)
            if name_raw:
                candidate_name = name_raw.decode(
                    "utf-16-le", errors="replace"
                ).rstrip("\0").strip()
                candidate_name = (
                    candidate_name.replace("Hands-Free HF", "")
                    .replace("Hands-Free AG", "")
                    .strip()
                )
                if (
                    name == "Bluetooth device"
                    and candidate_name
                    and candidate_name != "Bluetooth device"
                ):
                    name = candidate_name

            battery_raw, battery_type = get_property(parent_node, battery_key)
            level = _parse_battery_level(battery_raw, battery_type)
            if level is not None:
                break

        previous = devices.get(address)
        if previous is not None:
            previous_name, previous_level, _previous_kind = previous
            if level is None:
                level = previous_level
            elif previous_level is not None:
                level = min(level, previous_level)
            if name == "Bluetooth device":
                name = previous_name

        kind = device_kind(name)
        devices[address] = (name, level, kind)

    return devices


def _parse_battery_level(raw: Optional[bytes], property_type: Optional[int]) -> Optional[int]:
    """Parse the supported Windows representations of a battery percentage."""
    if not raw:
        return None
    if property_type == 0x03 and len(raw) >= 1:
        candidate = raw[0]
    elif property_type == 0x07 and len(raw) >= 4:
        candidate = struct.unpack_from("<I", raw)[0]
    else:
        return None
    return candidate if 0 <= candidate <= 100 else None


def read_batteries(include_nearby: bool = False) -> DeviceMap:
    """Read connected devices; nearby advertisements require explicit opt-in."""
    if sys.platform != "win32":
        raise RuntimeError("GearPulse supports Windows only.")

    # Windows is the authority for connection state. Never fall back to
    # treating all advertisers as connected when this reader fails.
    try:
        devices = _read_batteries_windows()
    except Exception as error:
        log_failure("Windows battery reader", error)
        if not include_nearby:
            raise
        devices = {}

    try:
        from ble_scanner import normalize_device_identifier, scan_ble_devices_sync

        ble_devices = scan_ble_devices_sync(
            connected_addresses=frozenset(devices),
            include_nearby=include_nearby,
        )
    except Exception as error:
        log_failure("BLE scan", error)
        if devices:
            return devices
        raise

    for address, name, level in ble_devices:
        identifier = normalize_device_identifier(address)
        previous = devices.get(identifier)
        if previous is None:
            if not include_nearby:
                continue
            devices[identifier] = (name, level, device_kind(name))
            continue

        previous_name, previous_level, previous_kind = previous
        merged_level = level if level is not None else previous_level
        merged_name = previous_name if previous_name != "Bluetooth device" else name
        merged_kind = previous_kind if previous_kind != "other" else device_kind(merged_name)
        devices[identifier] = (merged_name, merged_level, merged_kind)

    return devices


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
        "C:/Windows/Fonts/arialnb.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
        "/usr/share/fonts/opentype/urw-base35/NimbusSansNarrow-Bold.otf",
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
    """Render a device glyph beside its battery percentage in a 64px tray icon."""
    scale = 4
    image = Image.new("RGBA", (64 * scale, 64 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    color = (148, 163, 184, 255) if level is None else battery_color(max(0, min(100, int(level))))
    white = (248, 250, 252, 255)
    dark = (15, 23, 42, 255)
    p = lambda n: n * scale

    if kind == "headset":
        draw.arc((p(4), p(5), p(25), p(34)), start=180, end=360, fill=white, width=p(4))
        draw.rounded_rectangle((p(2), p(18), p(8), p(34)), radius=p(2), fill=color, outline=white, width=p(1))
        draw.rounded_rectangle((p(25), p(18), p(31), p(34)), radius=p(2), fill=color, outline=white, width=p(1))
    elif kind == "controller":
        draw.rounded_rectangle((p(2), p(12), p(31), p(31)), radius=p(6), fill=dark, outline=white, width=p(2))
        draw.rounded_rectangle((p(6), p(19), p(13), p(21)), radius=p(1), fill=white)
        draw.rounded_rectangle((p(8), p(16), p(10), p(24)), radius=p(1), fill=white)
        draw.ellipse((p(19), p(17), p(23), p(21)), fill=color)
        draw.ellipse((p(25), p(22), p(29), p(26)), fill=color)
    elif kind == "phone":
        draw.rounded_rectangle((p(7), p(5), p(27), p(36)), radius=p(3), fill=(51, 65, 85, 255), outline=white, width=p(2))
        draw.rounded_rectangle((p(10), p(9), p(24), p(30)), radius=p(2), fill=color)
        draw.ellipse((p(15), p(32), p(19), p(35)), fill=white)
    elif kind == "mouse":
        draw.rounded_rectangle((p(7), p(5), p(27), p(36)), radius=p(9), fill=dark, outline=white, width=p(2))
        draw.line((p(17), p(6), p(17), p(19)), fill=white, width=p(1))
        draw.line((p(8), p(20), p(26), p(20)), fill=white, width=p(1))
        draw.rounded_rectangle((p(15), p(10), p(19), p(17)), radius=p(2), fill=color)
    elif kind == "keyboard":
        draw.rounded_rectangle((p(2), p(10), p(31), p(32)), radius=p(3), fill=dark, outline=white, width=p(2))
        for row in (15, 21):
            for column in (7, 13, 19, 25):
                draw.rectangle((p(column), p(row), p(column + 2), p(row + 2)), fill=white)
        draw.rounded_rectangle((p(9), p(27), p(24), p(29)), radius=p(1), fill=color)
    else:
        draw.line(
            ((p(14), p(4)), (p(14), p(36)), (p(29), p(26)), (p(14), p(20)), (p(29), p(12)), (p(14), p(4))),
            fill=white,
            width=p(4),
            joint="curve",
        )

    if level is not None:
        value = str(max(0, min(100, int(level))))
        font_size = 42
        font = _load_font(font_size * scale)
        while font_size > 16:
            bounds = draw.textbbox((0, 0), value, font=font, stroke_width=p(1))
            if bounds[2] - bounds[0] <= p(44) and bounds[3] - bounds[1] <= p(30):
                break
            font_size -= 1
            font = _load_font(font_size * scale)
        draw.text(
            (p(41), p(22)),
            value,
            font=font,
            fill=white,
            anchor="mm",
            stroke_width=p(1),
            stroke_fill=dark,
        )

    draw.rounded_rectangle((p(3), p(44), p(61), p(52)), radius=p(3), fill=(51, 65, 85, 255))
    if level is None:
        draw.rounded_rectangle((p(28), p(45), p(36), p(51)), radius=p(2), fill=color)
    else:
        right = p(3) + int(p(58) * max(0, min(100, int(level))) / 100)
        if right > p(3):
            draw.rounded_rectangle((p(3), p(44), right, p(52)), radius=p(3), fill=color)

    return image.resize((64, 64), Image.Resampling.LANCZOS)

def device_icon_key(name: str, kind: str) -> str:
    """Create a stable unique key for each connected Bluetooth device."""
    return f"{kind}:{name.casefold().strip()}"


def format_device_tooltip(name: str, level: Optional[int], kind: str, status: Optional[str] = None) -> str:
    """Build the hover text for one device's tray icon."""
    labels = {
        "controller": "Controller", "headset": "Headset", "phone": "Phone",
        "mouse": "Mouse", "keyboard": "Keyboard", "other": "Bluetooth device",
    }
    if status:
        return f"{APP_NAME} - {status}"[:127]
    if level is None:
        return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name} - no battery value"[:127]
    return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name} - {level}%"[:127]


class TrayApp:
    """Own one separate Windows tray icon per device."""

    def __init__(self) -> None:
        self.icons: Dict[str, pystray.Icon] = {}
        self.lock = threading.RLock()
        self.include_nearby = False

    def _menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem("Refresh all devices", lambda _icon, _item: refresh_requested.set()),
            pystray.MenuItem(
                "Show nearby BLE devices (discovery only)",
                self._toggle_nearby,
                checked=lambda _item: self.include_nearby,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit GearPulse", lambda _icon, _item: self.stop()),
        )

    def _toggle_nearby(self, _icon, _item) -> None:
        with self.lock:
            self.include_nearby = not self.include_nearby
            for icon in self.icons.values():
                icon.update_menu()
        refresh_requested.set()

    def update(self, devices: DeviceMap, status: Optional[str] = None) -> None:
        """Create/update the correct tray representation for the detected devices."""
        # Show one icon per detected device in the Windows notification area.
        desired: Dict[str, Tuple[str, Optional[int], str]] = {}
        if status:
            desired["__status__"] = (status, None, "other")
        elif not devices:
            desired["__status__"] = ("No Bluetooth devices detected", None, "other")
        else:
            count = len(devices)
            battery_count = sum(
                level is not None for _name, level, _kind in devices.values()
            )
            for identifier, (name, level, kind) in devices.items():
                key = device_icon_key(identifier, kind)
                desired[key] = (
                    f"{name} ({count} devices; {battery_count} with battery)",
                    level,
                    kind,
                )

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

    def notify_low_battery(self, identifier: str, name: str, level: int, kind: str) -> None:
        key = device_icon_key(identifier, kind)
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

def refresh_devices(app: TrayApp) -> None:
    """Read devices, keep one tray icon per device, and warn on low batteries."""
    global warned_devices
    include_nearby = app.include_nearby
    devices = read_batteries(include_nearby=include_nearby)
    # A menu change during discovery must not publish the old mode's result.
    if include_nearby != app.include_nearby:
        return
    # Missing devices or battery readings do not mean the battery was charged.
    # Keep warnings until a measured level above LOW_BATTERY resets them below.

    app.update(devices)

    for identifier, (name, level, kind) in devices.items():
        key = device_icon_key(identifier, kind)
        if level is not None and level <= LOW_BATTERY and key not in warned_devices:
            app.notify_low_battery(identifier, name, level, kind)
            warned_devices.add(key)
        elif level is not None and level > LOW_BATTERY:
            warned_devices.discard(key)


def background_worker(app: TrayApp) -> None:
    """Poll Bluetooth devices in the background and refresh their individual icons."""
    while not stop_requested.is_set():
        try:
            refresh_devices(app)
        except Exception as error:
            log_failure("Background refresh", error)
            # Show a neutral GearPulse status icon rather than keeping stale levels.
            app.update({}, status="Battery information unavailable")

        refresh_requested.wait(REFRESH_SECONDS)
        refresh_requested.clear()


def request_refresh(_icon, _item) -> None:
    refresh_requested.set()


def quit_app(_icon, _item) -> None:
    stop_requested.set()
    refresh_requested.set()

@contextmanager
def _single_instance_windows():
    """Keep one app per Windows session; Windows closes the handle on a crash."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, _INSTANCE_MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)

    if error == 183:  # ERROR_ALREADY_EXISTS; never wait for the running app.
        kernel.CloseHandle(handle)
        yield False
        return

    try:
        # Object existence is the guard; no mutex ownership or lock file needed.
        yield True
    finally:
        kernel.CloseHandle(handle)

def main() -> None:
    """Start individual device icons in the Windows notification area."""
    if sys.platform != "win32":
        raise RuntimeError("GearPulse supports Windows only.")

    with _single_instance_windows() as first_instance:
        if not first_instance:
            return

        app = TrayApp()

        worker = threading.Thread(
            target=background_worker,
            args=(app,),
            name="GearPulseBatteryPoller",
            daemon=True,
        )
        worker.start()

        try:
            while not stop_requested.wait(0.5):
                pass
        finally:
            app.stop()
            worker.join(timeout=2)


if __name__ == "__main__":
    main()
