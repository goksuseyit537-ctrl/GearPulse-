<div align="center">

# 🎮 GearPulse

**Your gaming gear. Always charged.**

A lightweight desktop companion that detects Bluetooth devices, including phones, wireless headphones, and controllers, and shows battery levels when the device and operating system expose them.

</div>

## Features

- No dashboard or regular app window; GearPulse runs in the Windows system tray or macOS menu bar.
- Windows shows a separate tray icon for every detected Bluetooth device, including phones, headphones, controllers, and other devices; devices without a readable battery value remain visible.
- The Windows icon shows the device's battery percentage when available; hover to see its name and device counts. On macOS, the menu-bar tooltip lists detected devices, battery values when available, and device/battery-report counts.
- Tray/menu-bar actions to refresh device information or quit GearPulse.
- Low-battery notifications at 20% or less.
- Background checks every two minutes to keep resource usage low.
- No analytics or account required. GearPulse does not send device data over the internet.

## Download

**[Download the latest version of GearPulse](https://github.com/goksuseyit537-ctrl/GearPulse-/releases/latest)**

On the Releases page, download the file for your system:

- **Windows:** `GearPulse.exe`
- **macOS:** `GearPulse-macOS.zip`

If the files are not visible yet, wait a few minutes while GitHub builds them. You can also download the source code using **Code → Download ZIP** on this page; running from source requires Python 3.10 or newer.

## Quick start

### Windows

1. Download `GearPulse.exe` from Releases.
2. Open the file. Windows may show a SmartScreen warning because the app is not code-signed.
3. GearPulse starts in the notification area next to the clock; it does not open a dashboard.
4. If you do not see the icons, click the small `^` arrow by the clock and look for the GearPulse device icons.
5. Hover over an icon to see that device's name, battery level (when available), and device counts. Right-click any GearPulse icon to refresh all devices or quit.

### macOS

1. Download and unzip `GearPulse-macOS.zip`.
2. Move `GearPulse.app` to Applications and open it.
3. GearPulse runs in the menu bar without opening a dashboard.
4. Hover over the icon for battery information; use its menu to refresh or quit.

The macOS battery reader depends on the information reported by `system_profiler`. Not every device exposes its battery level.

On Windows, GearPulse displays one icon per detected Bluetooth device, with its battery percentage overlaid on the icon and a colored charge bar when available. Devices without a readable percentage remain visible and are marked as having no battery value in the tooltip. On macOS, the menu bar shows the device with the lowest reported battery level (or a neutral icon if none report one), and the tooltip lists all detected devices and counts.

## Battery colors

| Color | Battery level |
| --- | ---: |
| 🟢 Green | Above 50% |
| 🟠 Orange | 21–50% |
| 🔴 Red | 20% or less |

## Compatibility notes

- GearPulse reads battery levels reported by the operating system. It cannot retrieve a percentage that the device or operating system does not provide.
- GearPulse does not actively scan for BLE advertisements; it lists present Bluetooth device nodes from Windows Configuration Manager and connected devices from macOS System Profiler. Devices not exposed by the operating system will not appear.
- Bluetooth devices are the main target. Devices connected through proprietary 2.4 GHz USB receivers may not report a battery level through the supported system interfaces.
- Device names are used only to label devices in the app. The app does not upload them.
- The macOS version needs testing on real Macs and may show fewer devices than Windows.

## Run from source

Requires Python 3.10 or newer.

```bash
python -m pip install -r requirements.txt
python gearpulse.py
```

On Windows, use PowerShell or Command Prompt in the project folder. On macOS, run the command in Terminal.

## Build downloads

The GitHub Actions workflow in `.github/workflows/build.yml` builds Windows and macOS downloads when a GitHub Release is published and attaches them to that release.

## Credits

Made by **Turbo**.

**AI assistance:** Code review, implementation suggestions, and repository changes in this development branch were assisted by **ChatGPT** (OpenAI). **Claude** (Anthropic) is also credited for AI assistance.

*AI assistants are credited here for transparency; they are not GitHub user accounts and do not appear as human contributors in GitHub's Contributors graph.*
