# GearPulse 6.0.1

See which Bluetooth device needs charging first, right from the Windows taskbar.

[**Download GearPulse for Windows**](https://github.com/goksuseyit537-ctrl/GearPulse-/releases/latest/download/GearPulse.exe)  |  [Release notes and checksums](https://github.com/goksuseyit537-ctrl/GearPulse-/releases/latest)

<img src="assets/dashboard.png" width="660" alt="Example dashboard cards for a headset at 14%, a mouse at 67% and a keyboard at 100%">

## Connection status

The dashboard lists connected Bluetooth devices first. Version 6.0.1 fixes pairing detection for Bluetooth LE devices such as Xbox Wireless Controllers. If a direct battery read fails, GearPulse can still use the Windows battery property.

Below the active cards, **Paired / Not connected** lists saved Bluetooth pairings. **USB audio** identifies attached USB audio devices, including wireless receivers. A plugged-in receiver cannot confirm that its headset is on. These extra rows never count as Bluetooth connections, trigger alerts or display cached percentages.

## Start here

1. Quit an older version from its tray menu, replace the EXE and run it. This portable app is unsigned, so Windows may show a SmartScreen warning.
2. Connect a paired device in Windows. The dashboard lists the lowest batteries first. A dash means the device has no readable percentage.
3. Press **F5** for a fresh reading. Automatic checks run about every 30 seconds. Each chart shows up to one hour of readings for that device during this session.
4. Choose **Warn at** (10, 15, 20, 25, 30, 40 or 50%, default 20%). **Mute alerts** silences notifications until you resume them or restart.

Close the window or press **Esc** to keep monitoring in the tray. Click the GearPulse icon to reopen it. Uncheck **Show at launch** for a tray-only start. Right-click for discovery, refresh or **Quit GearPulse**.

The main taskbar strip fits up to six devices. Hover for details about additional devices. When space is tight or the taskbar is vertical, GearPulse switches to individual tray icons.

## Privacy

Battery history stays in memory and clears on exit. Only the warning threshold and launch preference go into `%LOCALAPPDATA%\GearPulse\preferences.json`. Nearby BLE discovery starts off and never connects to unpaired advertisers.

## Compatibility notes

- GearPulse reads Windows battery properties and the standard BLE Battery Level characteristic. It cannot retrieve a percentage that the device does not expose or allow the app to read.
- Classic Bluetooth headsets report their percentage through their Hands-Free service; GearPulse reads it there. If a device exposes no percentage, it still appears with `no battery value`.
- Connected BLE devices are asked for their standard battery characteristic directly, without a scan. GearPulse only does this for paired devices in Windows' connected-device list. Nearby discovery is optional and never authorizes battery connections to unconnected devices; these entries show `no battery value`.
- If Windows' connected-device reader fails, the default mode reports battery information unavailable rather than falling back to all nearby devices.
- BLE Battery Level reads require the standard Battery Service to be exposed and accessible. Some devices require pairing, do not implement that service, or intentionally do not disclose battery percentage. Devices connected by cable or through a 2.4 GHz USB receiver are not Bluetooth devices, so GearPulse does not show them.
- Device names are used only to label devices in the app. The app does not upload them.
- GearPulse currently supports Windows only.

## Local diagnostic log

Bluetooth reader, scan and background-refresh errors are recorded only on your
computer in `%LOCALAPPDATA%\GearPulse\gearpulse.log`. If `LOCALAPPDATA` is not set,
GearPulse uses the current user's `AppData\Local\GearPulse` folder instead.
The folder is created when an error is first recorded; nothing is uploaded.

Each entry contains a timestamp, the failing operation, the exception class and,
if Windows gave one, its numeric error code.
Device names, Bluetooth addresses, exception messages and tracebacks are not logged.
The current log is limited to 128 KiB, with at most two rotated backups
(`gearpulse.log.1` and `gearpulse.log.2`), about 384 KiB total.
Repeated failures of the same operation are recorded at most once every five
minutes. This also groups optional BLE battery-read failures across all devices,
so devices without an accessible Battery Service do not fill the log.
If the folder cannot be written or the disk is full, GearPulse continues without
logging. You can delete these files; they are recreated for future errors.

## Run from source

Requires Python 3.10 or newer.

```bash
python -m pip install -r requirements.txt
python gearpulse.py
```

On Windows, use PowerShell or Command Prompt in the project folder.

## Build downloads

GitHub Actions tests the app and builds the Windows executable and SHA-256 checksum for code changes. Download the GearPulse-windows artifact from the successful run for the release commit.

## Authors and contributors

Created by [**Turbo**](https://github.com/goksuseyit537-ctrl). **ChatGPT (OpenAI)** assisted with the 6.0.0 dashboard, implementation, review and release. [**Claude Code**](https://claude.ai/code) contributed to earlier versions.
