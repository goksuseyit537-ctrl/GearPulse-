"""Nearby Bluetooth Low Energy discovery and Battery Service reads for GearPulse.

This module deliberately contains no GUI code. It can be called from GearPulse's
existing background worker so BLE scanning never blocks the Windows tray loop.
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional

from bleak import BleakClient, BleakScanner

from local_log import log_failure


BATTERY_SERVICE_UUID = "0000180f-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"
SCAN_SECONDS = 8.0
CONNECTION_TIMEOUT = 8.0
MAX_CONCURRENT_CONNECTIONS = 4


def normalize_device_identifier(address: str) -> str:
    """Normalize a Bluetooth address so Windows PnP and Bleak IDs can be joined."""
    value = str(address).strip()
    compact = re.sub(r"[^0-9A-Fa-f]", "", value).upper()
    return compact or value.casefold()


def parse_battery_level(value: object) -> Optional[int]:
    """Parse the first byte of the standard BLE Battery Level characteristic."""
    if value is None:
        return None
    try:
        payload = bytes(value)
    except (TypeError, ValueError):
        return None
    if not payload:
        return None
    percent = payload[0]
    return percent if 0 <= percent <= 100 else None


async def read_battery_level(
    device: object,
    semaphore: asyncio.Semaphore,
    timeout: float = CONNECTION_TIMEOUT,
) -> Optional[int]:
    """Read an optional BLE Battery Level value without failing device discovery."""
    async with semaphore:
        try:
            async with BleakClient(device, timeout=timeout) as client:
                value = await asyncio.wait_for(
                    client.read_gatt_char(BATTERY_LEVEL_UUID),
                    timeout=timeout,
                )
                return parse_battery_level(value)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Missing services, pairing requirements and connection failures are normal.
            # One shared, throttled entry avoids logging every nearby device.
            log_failure("BLE battery read", error)
            return None


async def scan_ble_devices(
    scan_seconds: float = SCAN_SECONDS,
    connection_timeout: float = CONNECTION_TIMEOUT,
    max_connections: int = MAX_CONCURRENT_CONNECTIONS,
    *,
    connected_addresses: frozenset[str] = frozenset(),
    include_nearby: bool = False,
) -> list[tuple[str, str, Optional[int]]]:
    """Return connected BLE devices, optionally including nearby advertisers.

    Only addresses reported as connected by Windows may receive GATT reads.
    Nearby entries are discovery-only, even when explicitly included. The
    default empty allowlist never opens a connection.
    """
    if scan_seconds <= 0:
        raise ValueError("scan_seconds must be greater than zero")
    if connection_timeout <= 0:
        raise ValueError("connection_timeout must be greater than zero")
    if max_connections < 1:
        raise ValueError("max_connections must be at least one")

    allowed = {
        normalize_device_identifier(address) for address in connected_addresses
    }
    if not allowed and not include_nearby:
        return []

    advertisements = await BleakScanner.discover(
        timeout=scan_seconds,
        return_adv=True,
    )

    discovered: dict[str, tuple[str, str, object]] = {}
    for device, advertisement in advertisements.values():
        address = str(getattr(device, "address", "") or "").strip()
        if not address:
            continue
        name = (
            getattr(device, "name", None)
            or getattr(advertisement, "local_name", None)
            or "Unknown BLE device"
        )
        identifier = normalize_device_identifier(address)
        if identifier not in allowed and not include_nearby:
            continue
        discovered[identifier] = (address, str(name), device)

    if not discovered:
        return []

    semaphore = asyncio.Semaphore(max_connections)

    async def read_one(
        item: tuple[str, str, object],
    ) -> tuple[str, str, Optional[int]]:
        address, name, device = item
        if normalize_device_identifier(address) not in allowed:
            return address, name, None
        level = await read_battery_level(
            device,
            semaphore,
            timeout=connection_timeout,
        )
        return address, name, level

    results = await asyncio.gather(
        *(read_one(item) for item in discovered.values())
    )
    return sorted(results, key=lambda item: (item[1].casefold(), item[0]))


def scan_ble_devices_sync(
    *,
    connected_addresses: frozenset[str] = frozenset(),
    include_nearby: bool = False,
) -> list[tuple[str, str, Optional[int]]]:
    """Synchronous adapter for GearPulse's background worker thread."""
    return asyncio.run(
        scan_ble_devices(
            connected_addresses=connected_addresses,
            include_nearby=include_nearby,
        )
    )
