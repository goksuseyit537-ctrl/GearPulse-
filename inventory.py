"""Windows device inventory for the dashboard. No discovery or GATT access."""
import asyncio
from local_log import log_failure


async def other_devices(active):
    from winrt.system import unbox_string
    from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothLEDevice
    from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind

    async def paired(protocol):
        key = "System.Devices.Aep.DeviceAddress"
        items = await DeviceInformation.find_all_async(
            protocol.get_device_selector_from_pairing_state(True),
            [key, "System.Devices.Aep.IsPaired"],
            DeviceInformationKind.ASSOCIATION_ENDPOINT,
        )
        names = {}
        for item in items:
            if item.pairing.is_paired and key in item.properties and item.name:
                address = unbox_string(item.properties[key]).replace(":", "").upper()
                if address and address not in active:
                    names[address] = item.name
        return names

    async def usb_audio():
        selector = ('System.Devices.ClassGuid:="{4d36e96c-e325-11ce-bfc1-08002be10318}" '
                    'AND System.Devices.Present:=System.StructuredQueryType.Boolean#True')
        items = await DeviceInformation.find_all_async(selector, [], DeviceInformationKind.DEVICE)
        return {item.id: item.name for item in items
                if item.id.upper().startswith("USB\\") and item.name}

    results = await asyncio.gather(
        paired(BluetoothDevice), paired(BluetoothLEDevice), usb_audio(), return_exceptions=True
    )
    saved, usb = {}, {}
    for index, result in enumerate(results):
        if isinstance(result, Exception):
            log_failure("Dashboard inventory", result)
        else:
            (usb if index == 2 else saved).update(result)
    return tuple((name, label) for group, label in (
        (usb, "USB audio  /  Battery unavailable"),
        (saved, "Paired  /  Not connected"),
    ) for name in sorted(group.values(), key=str.casefold))


async def inventory(active):
    return await asyncio.wait_for(other_devices(active), timeout=4)
