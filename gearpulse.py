"""GearPulse: a tiny Bluetooth battery indicator for the Windows taskbar.

There is intentionally no dashboard or normal application window. The app
shows a small strip beside the Windows notification area and one tray icon.
"""

from __future__ import annotations

import asyncio
import re
import struct
import sys
import threading
import uuid
from contextlib import contextmanager
from typing import Dict, Optional, Tuple

import pystray

from device_icons import LOW_BATTERY, level_text, make_tray_icon, taskbar_uses_light_theme
from local_log import log_failure
from taskbar_strip import TaskbarStrip


APP_NAME = "GearPulse"
REFRESH_SECONDS = 30
_INSTANCE_MUTEX_NAME = r"Local\GearPulse.SingleInstance"

# Normalized Bluetooth identifier -> (display name, battery percentage, device type)
DeviceMap = Dict[str, Tuple[str, Optional[int], str]]

stop_requested = threading.Event()
refresh_requested = threading.Event()
warned_devices: set[str] = set()
# Bluetooth identifier -> last type the device reported about itself
known_kinds: Dict[str, str] = {}


def kind_from_class(class_of_device: int) -> Optional[str]:
    """Read the type a classic Bluetooth device reports about itself."""
    major = (class_of_device >> 8) & 0x1F
    minor = (class_of_device >> 2) & 0x3F
    if major == 2:
        return "phone"
    if major == 4:  # audio/video
        return {
            1: "headset", 2: "headset", 6: "headset", 4: "microphone",
            5: "speaker", 7: "speaker", 10: "speaker",
        }.get(minor)
    if major == 5:  # peripheral: game input in the low bits, keys/pointer above
        if minor & 0x0F in (1, 2):
            return "controller"
        return {1: "keyboard", 2: "mouse", 3: "keyboard"}.get(minor >> 4)
    return None


def kind_from_appearance(appearance: int) -> Optional[str]:
    """Read the type a Bluetooth Low Energy device reports about itself."""
    exact = {
        0x03C1: "keyboard", 0x03C2: "mouse", 0x03C3: "controller", 0x03C4: "controller",
    }.get(appearance)
    # The upper ten bits hold the category: phone, audio sink, wearable audio.
    return exact or {1: "phone", 33: "speaker", 37: "headset"}.get(appearance >> 6)


def device_kind(device_name: str, metadata: str = "") -> str:
    """Classify a Bluetooth device by name when it does not report its type."""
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
    if re.search(r"\b(microphone|mikrofon)\b", name):
        return "microphone"
    if re.search(r"\b(speaker|soundbar|lautsprecher)\b", name):
        return "speaker"
    return "other"


async def _connected_ble_kinds() -> Dict[str, Optional[str]]:
    """Return address -> reported type of BLE devices Windows is connected to."""
    from winrt.windows.devices.bluetooth import BluetoothConnectionStatus, BluetoothLEDevice
    from winrt.windows.devices.enumeration import DeviceInformation

    selector = BluetoothLEDevice.get_device_selector_from_connection_status(
        BluetoothConnectionStatus.CONNECTED
    )
    kinds: Dict[str, Optional[str]] = {}
    for info in await DeviceInformation.find_all_async_aqs_filter(selector):
        device = await BluetoothLEDevice.from_id_async(info.id)
        if device is not None:
            with device:
                kinds[f"{device.bluetooth_address:012X}"] = kind_from_appearance(
                    device.appearance.raw_value
                )
    return kinds


def _connected_device_kinds() -> Dict[str, Optional[str]]:
    """Return every address Windows reports as connected and its reported type."""
    kinds = {
        address: kind_from_class(class_of_device)
        for address, class_of_device in _connected_bluetooth_classes_windows().items()
    }
    try:
        for address, kind in asyncio.run(_connected_ble_kinds()).items():
            kinds[address] = kinds.get(address) or kind
    except Exception as error:  # the classic list alone is still useful
        log_failure("BLE connection list", error)
    # One unanswered question must not change a device's picture or warn again.
    known_kinds.update({address: kind for address, kind in kinds.items() if kind})
    return {address: known_kinds.get(address) for address in kinds}


def _connected_bluetooth_classes_windows() -> Dict[str, int]:
    """Return connected addresses with their Class of Device, without scanning."""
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
        return {}

    classes: Dict[str, int] = {}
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
                            classes[f"{device_info.Address:012X}"] = device_info.ulClassofDevice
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

    return classes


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
    reported_kinds = _connected_device_kinds()
    connected_addresses = set(reported_kinds)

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

        kind = reported_kinds.get(address) or device_kind(name)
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


def device_icon_key(name: str, kind: str) -> str:
    """Create a stable unique key for each connected Bluetooth device."""
    return f"{kind}:{name.casefold().strip()}"


def format_device_tooltip(name: str, level: Optional[int], kind: str, status: Optional[str] = None) -> str:
    """Build the hover text for one device."""
    labels = {
        "controller": "Controller", "headset": "Headset", "phone": "Phone",
        "mouse": "Mouse", "keyboard": "Keyboard", "speaker": "Speaker",
        "microphone": "Microphone", "other": "Bluetooth device",
    }
    if status:
        return f"{APP_NAME} - {status}"[:127]
    if level is None:
        return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name} - no battery value"[:127]
    return f"{APP_NAME} - {labels.get(kind, 'Bluetooth device')}: {name} - {level}%"[:127]


_OVERVIEW_ICON = "__overview__"


def format_overview(devices: DeviceMap) -> str:
    """Build the hover text for all devices, one line each."""
    return "\n".join(
        f"{name}: {'no battery value' if level is None else level_text(level)}"
        for name, level, _kind in devices.values()
    )


class TrayApp:
    """Show devices on the taskbar strip, or as tray icons when that cannot fit."""

    def __init__(self) -> None:
        self.icons: Dict[str, pystray.Icon] = {}
        self.lock = threading.RLock()
        self.include_nearby = False
        self._shown: Tuple[DeviceMap, Optional[str]] = ({}, None)
        self._strip_available = True
        self.strip = TaskbarStrip(self._menu, self._on_strip_available)

    def _on_strip_available(self, available: bool) -> None:
        """Switch between the strip and one tray icon per device."""
        with self.lock:
            if stop_requested.is_set() or available == self._strip_available:
                return
            self._strip_available = available
            self.update(*self._shown)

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
        with self.lock:
            if stop_requested.is_set():
                return
            self._shown = (devices, status)
            self._update_icons(devices, status)
            self.strip.show(
                [] if status else list(devices.values()), format_overview(devices)
            )

    def _update_icons(self, devices: DeviceMap, status: Optional[str]) -> None:
        # The strip shows the devices, so a single icon for the menu is enough.
        desired: Dict[str, Tuple[str, Optional[int], str]] = {}
        if status:
            desired["__status__"] = (status, None, "app")
        elif not devices:
            desired["__status__"] = ("No Bluetooth devices detected", None, "app")
        elif self._strip_available:
            desired[_OVERVIEW_ICON] = (format_overview(devices), None, "app")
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

        for key in list(self.icons):
            if key not in desired:
                try:
                    self.icons[key].stop()
                except Exception:
                    pass
                del self.icons[key]

        light = taskbar_uses_light_theme()
        for key, (name, level, kind) in desired.items():
            title = name[:127] if key == _OVERVIEW_ICON else format_device_tooltip(
                name, level, kind, status if key == "__status__" else None
            )
            image = make_tray_icon(level, kind, light)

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
            icon = self.icons.get(key) or self.icons.get(_OVERVIEW_ICON)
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
        self.strip.stop()


def refresh_devices(app: TrayApp) -> None:
    """Read devices, show them, and warn once per device on low batteries."""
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
    """Poll Bluetooth devices in the background and refresh what is shown."""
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
    """Start the taskbar strip and the tray icon."""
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
