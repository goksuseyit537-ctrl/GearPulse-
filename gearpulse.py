"""GearPulse for Windows. The tray and optional dashboard share one reader."""

from __future__ import annotations

import asyncio
import re
import struct
import sys
import threading
import uuid
from contextlib import contextmanager
from typing import Container, Dict, Iterable, NamedTuple, Optional, Tuple

import pystray

from device_icons import LOW_BATTERY, level_text, make_tray_icon, taskbar_uses_light_theme
from local_log import log_failure
from taskbar_strip import TaskbarStrip
import device_icons
from pulse import Preferences, Session
from inventory import inventory


APP_NAME = "GearPulse"
REFRESH_SECONDS = 30
BLE_READ_SECONDS = 8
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


class ConnectedDevice(NamedTuple):
    """What Windows reports about one connected Bluetooth device."""

    name: str = ""
    kind: Optional[str] = None
    level: Optional[int] = None


async def _read_ble_battery(device) -> Optional[int]:
    """Read the standard Battery Level over the connection Windows already has."""
    from winrt.windows.devices.bluetooth import BluetoothCacheMode
    from winrt.windows.devices.bluetooth.genericattributeprofile import GattCommunicationStatus

    from ble_scanner import BATTERY_LEVEL_UUID, BATTERY_SERVICE_UUID, parse_battery_level

    services = await device.get_gatt_services_for_uuid_async(uuid.UUID(BATTERY_SERVICE_UUID))
    for service in services.services or ():
        with service:
            found = await service.get_characteristics_for_uuid_async(uuid.UUID(BATTERY_LEVEL_UUID))
            for characteristic in found.characteristics or ():
                answer = await characteristic.read_value_with_cache_mode_async(
                    BluetoothCacheMode.UNCACHED
                )
                if answer.status == GattCommunicationStatus.SUCCESS:
                    return parse_battery_level(answer.value)
    return None


async def _connected_ble_devices() -> Dict[str, ConnectedDevice]:
    """Return the paired BLE devices Windows is connected to.

    They are asked directly: a connected device usually stops advertising, so
    a scan does not find it. Unpaired ones are left out, because any program
    can open a connection to a stranger's device nearby.
    """
    from winrt.windows.devices.bluetooth import BluetoothConnectionStatus, BluetoothLEDevice
    from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind
    from winrt.system import unbox_boolean, unbox_string

    devices: Dict[str, ConnectedDevice] = {}

    async def read(info) -> None:
        device = await asyncio.wait_for(BluetoothLEDevice.from_id_async(info.id), BLE_READ_SECONDS)
        if device is None:
            return
        with device:
            level = None
            try:
                level = await asyncio.wait_for(_read_ble_battery(device), BLE_READ_SECONDS)
            except Exception as error:  # not every device offers its battery
                log_failure("BLE battery read", error)
            devices[f"{device.bluetooth_address:012X}"] = ConnectedDevice(
                info.name or "", kind_from_appearance(device.appearance.raw_value), level
            )

    selector = BluetoothLEDevice.get_device_selector_from_connection_status(
        BluetoothConnectionStatus.CONNECTED
    )
    # The default kind returns is_paired=False even for paired Xbox controllers.
    connected_key = "System.Devices.Aep.IsConnected"
    address_key = "System.Devices.Aep.DeviceAddress"
    found = await DeviceInformation.find_all_async(
        selector, [connected_key, "System.Devices.Aep.IsPaired", address_key],
        DeviceInformationKind.ASSOCIATION_ENDPOINT,
    )
    slots = asyncio.Semaphore(4)

    async def bounded(info):
        async with slots:
            if not info.pairing.is_paired or connected_key not in info.properties:
                return
            if not unbox_boolean(info.properties[connected_key]):
                return
            # Keep the Windows metadata if the GATT handle cannot be opened.
            if address_key in info.properties:
                address = unbox_string(info.properties[address_key]).replace(":", "").upper()
                if re.fullmatch("[0-9A-F]{12}", address):
                    devices.setdefault(address, ConnectedDevice(info.name or ""))
            await read(info)

    results = await asyncio.gather(*(bounded(info) for info in found), return_exceptions=True)
    errors = [error for error in results if isinstance(error, Exception)]
    if errors:
        if not devices:
            raise errors[0]
        log_failure("BLE device unavailable", errors[0])
    return devices


def _connected_devices() -> Dict[str, ConnectedDevice]:
    """Join the classic and the BLE devices Windows reports as connected."""
    joined: Dict[str, ConnectedDevice] = {}
    failure: Optional[Exception] = None
    for operation, read in (
        ("Bluetooth connection list", _connected_classic_devices),
        ("BLE connection list", lambda: asyncio.run(_connected_ble_devices())),
    ):
        try:
            for address, device in read().items():
                known = joined.get(address, ConnectedDevice())
                joined[address] = ConnectedDevice(
                    known.name or device.name, known.kind or device.kind,
                    device.level if known.level is None else known.level,
                )
        except Exception as error:  # the other list alone is still useful
            log_failure(operation, error)
            failure = error
    if failure is not None and not joined:
        raise failure  # "nothing connected" would be a guess

    # One unanswered question must not change a device's picture or warn again.
    known_kinds.update({address: device.kind for address, device in joined.items() if device.kind})
    return {
        address: device._replace(kind=known_kinds.get(address))
        for address, device in joined.items()
    }


def _connected_classic_devices() -> Dict[str, ConnectedDevice]:
    """Return the classic Bluetooth devices Windows is connected to, without scanning."""
    if sys.platform != "win32":
        raise RuntimeError("The Windows Bluetooth reader can only run on Windows.")

    import ctypes
    from ctypes import wintypes

    class DeviceSearchParams(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("fReturnAuthenticated", wintypes.BOOL),
            ("fReturnRemembered", wintypes.BOOL),
            ("fReturnUnknown", wintypes.BOOL),
            ("fReturnConnected", wintypes.BOOL),
            ("fIssueInquiry", wintypes.BOOL),
            ("cTimeoutMultiplier", ctypes.c_ubyte),
            ("hRadio", wintypes.HANDLE),
        ]

    class SystemTime(ctypes.Structure):
        _fields_ = [("values", wintypes.WORD * 8)]

    class BluetoothDeviceInfo(ctypes.Structure):
        # Every field counts: Windows rejects the call if the size is wrong.
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("Address", ctypes.c_ulonglong),
            ("ulClassofDevice", wintypes.DWORD),
            ("fConnected", wintypes.BOOL),
            ("fRemembered", wintypes.BOOL),
            ("fAuthenticated", wintypes.BOOL),
            ("stLastSeen", SystemTime),
            ("stLastUsed", SystemTime),
            ("szName", wintypes.WCHAR * 248),
        ]

    bluetooth = ctypes.WinDLL("BluetoothAPIs", use_last_error=True)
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

    # hRadio stays empty: search every Bluetooth adapter of this computer.
    search_params = DeviceSearchParams(
        dwSize=ctypes.sizeof(DeviceSearchParams), fReturnConnected=True,
    )
    info = BluetoothDeviceInfo(dwSize=ctypes.sizeof(BluetoothDeviceInfo))
    search = bluetooth.BluetoothFindFirstDevice(
        ctypes.byref(search_params), ctypes.byref(info),
    )
    if not search:
        error = ctypes.get_last_error()
        if error in (259, 6):  # nothing connected, or no Bluetooth adapter
            return {}
        raise ctypes.WinError(error)

    devices: Dict[str, ConnectedDevice] = {}
    try:
        while True:
            if info.fConnected and (info.fRemembered or info.fAuthenticated):
                devices[f"{info.Address:012X}"] = ConnectedDevice(
                    info.szName, kind_from_class(info.ulClassofDevice)
                )
            info.dwSize = ctypes.sizeof(BluetoothDeviceInfo)
            if not bluetooth.BluetoothFindNextDevice(search, ctypes.byref(info)):
                return devices
    finally:
        bluetooth.BluetoothFindDeviceClose(search)


def _extract_bluetooth_address(device_id: str) -> Optional[str]:
    """Return the Bluetooth address in the Windows PnP ID of a device or service."""
    # Device: BTHENUM\DEV_<address>\...  Service: BTHENUM\{...}\...&<address>_C00000000
    match = re.search(
        r"DEV_([0-9A-F]{12})(?![0-9A-F])|&([0-9A-F]{12})_C[0-9A-F]{8}", device_id, re.IGNORECASE
    )
    return (match.group(1) or match.group(2)).upper() if match else None


def _join_windows_details(
    connected: Dict[str, ConnectedDevice],
    nodes: Iterable[Tuple[str, str, Optional[int]]],
) -> DeviceMap:
    """Add names and battery levels from (PnP ID, name, level) to connected devices.

    A headset's level is stored on its Hands-Free service, not on the device.
    """
    names: Dict[str, str] = {}
    levels: Dict[str, int] = {}
    for device_id, name, level in nodes:
        address = _extract_bluetooth_address(device_id)
        if address not in connected:
            continue
        # Services have names like "Headset Hands-Free AG"; the device has its own.
        if name and "\\DEV_" in device_id.upper():
            names[address] = name
        if level is not None:
            levels[address] = min(level, levels.get(address, level))

    devices: DeviceMap = {}
    for address, device in connected.items():
        name = names.get(address) or device.name or "Bluetooth device"
        level = levels.get(address) if device.level is None else device.level
        devices[address] = (name, level, device.kind or device_kind(name))
    return devices


def _read_batteries_windows() -> DeviceMap:
    """Read connected Bluetooth devices with their names and battery levels."""
    connected = _connected_devices()
    nodes: list[Tuple[str, str, Optional[int]]] = []
    if connected:
        try:
            nodes = _windows_bluetooth_nodes(connected)
        except Exception as error:  # the devices themselves are already known
            log_failure("Windows battery properties", error)
    return _join_windows_details(connected, nodes)


def _windows_bluetooth_nodes(
    addresses: Container[str],
) -> list[Tuple[str, str, Optional[int]]]:
    """Return (PnP ID, name, battery level) for the given devices and their services."""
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
        return []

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

    nodes: list[Tuple[str, str, Optional[int]]] = []
    for device_id in device_ids[:required_chars.value].split("\0"):
        if not device_id.upper().startswith(("BTHENUM\\", "BTHLE\\", "BTH\\")):
            continue
        if _extract_bluetooth_address(device_id) not in addresses:
            continue
        node = wintypes.DWORD(0)
        if cfg.CM_Locate_DevNodeW(ctypes.byref(node), device_id, 0) != 0:
            continue
        name_raw, _ = get_property(node.value, friendly_name_key)
        name = (name_raw or b"").decode("utf-16-le", errors="replace").rstrip("\0").strip()
        level = _parse_battery_level(*get_property(node.value, battery_key))
        nodes.append((device_id, name, level))
    return nodes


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
    if not include_nearby:
        return devices

    try:
        from ble_scanner import normalize_device_identifier, scan_ble_devices_sync

        ble_devices = scan_ble_devices_sync(
            connected_addresses=frozenset(devices),
            include_nearby=True,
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
        self.prefs = Preferences()
        device_icons.LOW_BATTERY = self.prefs.threshold
        self.session = Session()
        self.extras = ()
        self.open_panel = threading.Event()
        if self.prefs.show_at_launch:
            self.open_panel.set()
        self.badge = make_tray_icon(None, "app")
        self.muted = False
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
            self._update_icons(*self._shown)

    def _menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem("Open GearPulse", lambda: self.open_panel.set(), default=True),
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
            self.session.record(devices)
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

    def notify_low_battery(self, identifier: str, name: str, level: int, kind: str) -> bool:
        key = device_icon_key(identifier, kind)
        with self.lock:
            icon = self.icons.get(key) or self.icons.get(_OVERVIEW_ICON)
        if icon is not None:
            try:
                icon.notify(f"{name}: {level}%", "GearPulse: low battery")
            except Exception:
                return False
            return True
        return False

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

    threshold = getattr(getattr(app, "prefs", None), "threshold", LOW_BATTERY)
    for identifier, (name, level, kind) in devices.items():
        key = device_icon_key(identifier, kind)
        if (level is not None and level <= threshold and key not in warned_devices
                and not getattr(app, "muted", False)):
            if app.notify_low_battery(identifier, name, level, kind) is not False:
                warned_devices.add(key)
        elif level is not None and level > threshold:
            warned_devices.discard(key)


def background_worker(app: TrayApp) -> None:
    """Poll Bluetooth devices in the background and refresh what is shown."""
    while not stop_requested.is_set():
        try:
            refresh_devices(app)
            try:
                extras = asyncio.run(inventory(frozenset(app._shown[0])))
            except Exception as error:
                log_failure("Dashboard inventory", error)
                extras = ()
            with app.lock:
                if extras != app.extras:
                    app.extras = extras
                    app.session.revision += 1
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
            while not stop_requested.wait(0.15):
                if app.open_panel.is_set():
                    app.open_panel.clear()
                    try:
                        from dashboard import Dashboard
                        panel = Dashboard(app, refresh_requested, stop_requested)
                        panel.root.mainloop()
                    except Exception as error:
                        log_failure("Dashboard", error)
        finally:
            app.stop()
            worker.join(timeout=2)


if __name__ == "__main__":
    main()
