<div align="center">

# 🎮 GearPulse

**Your gaming gear. Always charged.**

A lightweight desktop companion that shows Bluetooth controller and headset battery levels.

</div>

## Features

- Battery dashboard for supported Bluetooth devices.
- Controller, headset, and general-device icons.
- Low-battery notifications at 20% or less.
- System-tray / menu-bar icon with the lowest reported battery level.
- Background checks every two minutes to keep resource usage low.
- No analytics or account required. GearPulse does not send device data over the internet.

## Download

**[Download the latest version of GearPulse](https://github.com/goksuseyit537-ctrl/GearPulse-/releases/latest)**

On the Releases page, download the file for your system:

- **Windows:** `GearPulse.exe`
- **macOS:** `GearPulse-macOS.zip`

If the files are not visible yet, wait a few minutes while GitHub builds them. You can also download the source code using **Code → Download ZIP** on this page; running from source requires Python 3.12 or newer.

## Quick start

### Windows

1. Download `GearPulse.exe` from Releases.
2. Open the file. Windows may show a SmartScreen warning because the app is not code-signed.
3. Connect your controller or headset over Bluetooth.
4. GearPulse opens its dashboard and adds an icon near the clock.
5. Close the dashboard window to keep GearPulse running in the system tray. Use **Quit GearPulse** in the tray menu to exit.

### macOS

1. Download and unzip `GearPulse-macOS.zip`.
2. Move `GearPulse.app` to Applications and open it.
3. Connect a supported Bluetooth device.
4. Open the dashboard from the menu-bar icon.

The macOS battery reader depends on the information reported by `system_profiler`. Not every device exposes its battery level.

## Battery colors

| Color | Battery level |
| --- | ---: |
| 🟢 Green | Above 50% |
| 🟠 Orange | 21–50% |
| 🔴 Red | 20% or less |

## Compatibility notes

- GearPulse reads battery levels reported by the operating system. It cannot retrieve a percentage that the device or operating system does not provide.
- Bluetooth devices are the main target. Devices connected through proprietary 2.4 GHz USB receivers may not report a battery level through the supported system interfaces.
- Device names are used only to label devices in the app. The app does not upload them.
- The macOS version needs testing on real Macs and may show fewer devices than Windows.

## Run from source

Requires Python 3.12 or newer.

```bash
python -m pip install -r requirements.txt
python gearpulse.py
```

On Windows, use PowerShell or Command Prompt in the project folder. On macOS, run the command in Terminal.

## Build downloads

The GitHub Actions workflow in `.github/workflows/build.yml` builds Windows and macOS downloads when a GitHub Release is published and attaches them to that release.

## Credits

Made by **Turbo** with help from **Claude**, an AI assistant by Anthropic.
