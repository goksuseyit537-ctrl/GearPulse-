<div align="center">

# 🎮 GearPulse

**Your gaming gear. Always charged.**

A lightweight desktop companion that detects Bluetooth devices, including phones, wireless headphones, and controllers, and shows battery levels when the device and operating system expose them.

</div>

## Features

- No dashboard or regular app window; GearPulse runs in the Windows system tray.
- Windows shows a separate tray icon only for Bluetooth devices Windows reports as currently connected; devices without a readable battery value remain visible while connected.
- The Windows icon shows the device's battery percentage when available; hover to see its name and device counts.
- Tray menu actions to refresh device information or quit GearPulse.
- Low-battery notifications at 20% or less.
- Checks connection and battery state every 30 seconds to remove disconnected devices promptly.
- No analytics or account required. GearPulse does not send device data over the internet.

## Download

**[Download the latest version of GearPulse](https://github.com/goksuseyit537-ctrl/GearPulse-/releases/latest)**

On the Releases page, download:

- **Windows:** `GearPulse.exe`

If the files are not visible yet, wait a few minutes while GitHub builds them. You can also download the source code using **Code → Download ZIP** on this page; running from source requires Python 3.10 or newer.

## Quick start

### Windows

1. Download `GearPulse.exe` from Releases.
2. Open the file. Windows may show a SmartScreen warning because the app is not code-signed.
3. GearPulse starts in the notification area next to the clock; it does not open a dashboard.
4. If you do not see the icons, click the small `^` arrow by the clock and look for the GearPulse device icons.
5. Hover over an icon to see that device's name, battery level (when available), and device counts. Right-click any GearPulse icon to refresh all devices or quit.

GearPulse displays one icon per currently connected Bluetooth device, with its device symbol on the left and battery percentage on the right, plus a colored charge bar. Disconnected or merely paired devices are not shown. Connected devices without a readable percentage remain visible and are marked as having no battery value in the tooltip.

## Battery colors

| Color | Battery level |
| --- | ---: |
| 🟢 Green | Above 50% |
| 🟠 Orange | 21–50% |
| 🔴 Red | 20% or less |

## Compatibility notes

- GearPulse reads battery levels reported by the operating system. It cannot retrieve a percentage that the device or operating system does not provide.
- On Windows, GearPulse checks both the connected Bluetooth node and its parent device nodes for a battery percentage. If none exposes one, the device still appears with `no battery value`.
- GearPulse does not actively scan for nearby devices. It lists Bluetooth device nodes Windows reports as connected, matched to the operating system's live Bluetooth connection state. Devices not exposed by Windows will not appear.
- Bluetooth devices are the main target. Devices connected through proprietary 2.4 GHz USB receivers may not report a battery level through the supported system interfaces.
- Device names are used only to label devices in the app. The app does not upload them.
- GearPulse currently supports Windows only.

## Run from source

Requires Python 3.10 or newer.

```bash
python -m pip install -r requirements.txt
python gearpulse.py
```

On Windows, use PowerShell or Command Prompt in the project folder.

## Build downloads

The GitHub Actions workflow in `.github/workflows/build.yml` builds the Windows download when a GitHub Release is published and attaches it to that release.

## Credits

Made by **Turbo**.

**AI assistance:** Code review, implementation suggestions, and repository changes in this development branch were assisted by **ChatGPT** (OpenAI). **Claude** (Anthropic) is also credited for AI assistance.

*AI assistants are credited here for transparency; they are not GitHub user accounts and do not appear as human contributors in GitHub's Contributors graph.*
