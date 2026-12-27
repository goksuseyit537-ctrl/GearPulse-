<div align="center">

# 🎮 GearPulse

**Your gaming gear. Always charged.**

<a href="https://github.com/goksuseyit537-ctrl/GearPulse-/releases/latest/download/GearPulse.exe"><img src="assets/download-windows.png" width="340" alt="Download GearPulse for Windows"></a>

Free. Windows may show a warning on first start because the app is not code-signed.

<img src="assets/demo.gif" width="800" alt="Animation: a headset at 46%, a mouse at 80% and a controller at 38% appear on the Windows taskbar. Later the controller drops to 20% and its number turns red.">

<sub>Illustration with example values, not a screen recording.</sub>

A lightweight Windows taskbar companion for Bluetooth devices that Windows reports as connected. It shows battery levels from Windows and Bluetooth Low Energy (BLE) when a connected device exposes them.

</div>

## Contributors

<table>
  <tr>
    <td align="center"><a href="https://github.com/goksuseyit537-ctrl"><img src="https://github.com/goksuseyit537-ctrl.png?size=128" width="64" height="64" alt=""><br><b>Turbo</b></a></td>
    <td align="center"><a href="https://claude.ai/code"><img src="https://github.com/claude.png?size=128" width="64" height="64" alt=""><br><b>Claude Code</b></a></td>
  </tr>
</table>

Who did what: see [Credits](#credits).

## Features

- No dashboard or regular app window. Each device appears on the Windows taskbar, left of the tray area, as a line symbol with its percentage beside it, for example a headphone symbol and `46%`.
- Every device type has its own symbol in the same style: headset, mouse, keyboard, controller, phone, speaker and microphone. A Bluetooth sign stands for a device whose type is unknown.
- GearPulse uses the type the device itself reports to Windows and falls back to its name only when it reports none. A "SteelSeries Aerox 3" is recognised as a mouse if it reports itself as one.
- Follows the light or dark taskbar and the display scaling. It never takes the focus and hides while a fullscreen game or video covers the taskbar's screen.
- By default, only paired Bluetooth devices reported as connected by Windows appear, including devices without a readable battery value.
- The tray menu's **Show nearby BLE devices (discovery only)** option adds nearby advertisers. It is off at every launch. GearPulse never opens a BLE connection to those unconnected devices.
- Hover over the display to see the device names.
- Tray menu actions to refresh device information or quit GearPulse.
- Low-battery notifications at 20% or less.
- Refreshes devices and battery information automatically in the background, so the tray interface stays responsive.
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
4. The connected devices appear on the taskbar, directly left of the small `^` arrow.
5. Hover over them to see the names. Right-click them, or the GearPulse battery icon in the tray (possibly behind the `^` arrow), to refresh all devices or quit.

If there is no room left of the tray because many windows are open, or if the taskbar is vertical, GearPulse shows one tray icon per device instead, with the symbol above the number. It switches back by itself when there is room again. The display appears on the main taskbar only and holds up to six devices; `+2` means two more, which are listed when you hover.

By default, the list contains only devices Windows reports as connected. The optional **Show nearby BLE devices (discovery only)** tray menu item also shows nearby advertisers without connecting to them. Turn it off again to return to connected devices only; the option is not saved between launches. Devices without a readable percentage remain visible and show `–` instead of a number.

## Battery colors

The percentage looks like normal taskbar text (white on a dark taskbar, dark on a light one). At 20% or less it turns red.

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

The GitHub Actions workflow in `.github/workflows/build.yml` builds the Windows download when a GitHub Release is published and attaches it to that release.

## Credits

Made by **Turbo**.

**AI assistance:** Code review, implementation suggestions, and repository changes in this development branch were assisted by **ChatGPT** (OpenAI). **[Claude Code](https://claude.ai/code)** (Anthropic) wrote earlier parts of GearPulse.

*AI assistants are credited here for transparency. Whether one also appears on GitHub depends on the author and co-author lines of the commits.*
