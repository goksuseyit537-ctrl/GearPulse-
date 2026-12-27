"""A small borderless strip on the Windows taskbar, left of the tray area.

A tray icon is a small square and cannot hold "glyph 46%" side by side, so this
strip shows it instead. It never takes the keyboard focus, and it hides while a
fullscreen window (a game, a video) covers the taskbar's screen.
"""

from __future__ import annotations

import sys
import threading
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

import device_icons
from device_icons import Device, make_strip_image, taskbar_uses_light_theme
from local_log import log_failure


class Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def covers(self, other: "Rect") -> bool:
        return (
            self.left <= other.left and self.top <= other.top
            and self.right >= other.right and self.bottom >= other.bottom
        )


class TaskbarSpace(NamedTuple):
    """One look at the taskbar; ``tray`` is None when looking failed for good."""

    number: int
    tray: Optional[Rect]
    buttons: List[Rect]


def strip_position(
    taskbar: Rect, tray: Rect, buttons: Sequence[Rect], width: int
) -> Optional[Tuple[int, int]]:
    """Return the strip's top-left corner, or None when there is no room.

    The strip belongs directly left of the tray area. Windows 11 puts the
    weather button there when the taskbar is left-aligned, so the space before
    the last button is tried as well. Buttons are never covered.
    """
    if taskbar.width <= taskbar.height:  # vertical taskbar (Windows 10)
        return None
    left_of_tray = sorted(
        (button for button in buttons
         if button.width > 0 and button.height > 0 and button.left < tray.left),
        key=lambda button: button.right,
    )
    right = tray.left
    for _attempt in range(2):
        end = left_of_tray[-1].right if left_of_tray else taskbar.left
        if right - width >= end:
            return right - width, taskbar.top
        if not left_of_tray:
            return None
        right = left_of_tray.pop().left
    return None


def taskbar_is_on_screen(taskbar: Rect, monitor: Rect) -> bool:
    """Return False while an auto-hiding taskbar is slid out of view."""
    visible = min(taskbar.bottom, monitor.bottom) - max(taskbar.top, monitor.top)
    return visible * 2 > taskbar.height


class TaskbarStrip:
    """Show devices on the taskbar from an own window thread.

    ``on_available`` is called with False when the strip cannot be shown (no
    room, vertical taskbar, an error) and with True when it can again. Hiding
    for a fullscreen window does not count as unavailable.
    """

    def __init__(self, menu: Callable[[], object], on_available: Callable[[bool], None]) -> None:
        self._menu = menu
        self._on_available = on_available
        self._lock = threading.Lock()
        self._devices: List[Device] = []
        self._tooltip = ""
        self._window: Optional["_StripWindow"] = None
        self._thread: Optional[threading.Thread] = None
        self._stopping = threading.Event()

    def show(self, devices: Sequence[Device], tooltip: str) -> None:
        """Replace the displayed devices; an empty list hides the strip."""
        with self._lock:
            self._devices = list(devices)
            self._tooltip = tooltip
        if self._thread is None and sys.platform == "win32" and devices:
            self._thread = threading.Thread(target=self._run, name="GearPulseStrip", daemon=True)
            self._thread.start()

    def content(self) -> Tuple[List[Device], str]:
        with self._lock:
            return list(self._devices), self._tooltip

    def _run(self) -> None:
        try:
            self._window = _StripWindow(self.content, self._menu, self._on_available, self._stopping)
            self._window.run()
        except Exception as error:
            log_failure("Taskbar strip", error)
        if not self._stopping.is_set():
            self._on_available(False)

    def stop(self) -> None:
        self._stopping.set()
        # "Quit" from the strip's own menu runs on the strip thread itself.
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)


class _StripWindow:
    """All Win32 calls of the strip; used on the strip thread only."""

    TICK_MS = 200
    SCAN_SECONDS = 2.0

    def __init__(self, content, menu, on_available, stopping) -> None:
        import ctypes
        from ctypes import wintypes as w

        self.ct, self.w = ctypes, w
        self._content, self._menu = content, menu
        self._on_available, self._stopping = on_available, stopping
        self._available: Optional[bool] = None
        self._space: Optional[TaskbarSpace] = None
        self._looks_without_room: set = set()
        self._scan_wanted = threading.Event()
        self._scan_now = threading.Event()
        self._drawn = None
        self._placed = None
        self._visible = False
        self._menu_open = False
        self._menu_had_focus = False
        self._menu_unfocused_ticks = 0
        self._failure: Optional[Exception] = None
        self._tip_text = None
        self._bind()
        self._create()

    # --- Win32 declarations -------------------------------------------------

    def _bind(self) -> None:
        ct, w = self.ct, self.w
        LRESULT = ct.c_ssize_t
        self.user32 = u = ct.WinDLL("user32", use_last_error=True)
        self.gdi32 = g = ct.WinDLL("gdi32", use_last_error=True)
        self.kernel32 = k = ct.WinDLL("kernel32", use_last_error=True)
        self.dwmapi = ct.WinDLL("dwmapi")
        self.WNDPROC = ct.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.EVENTPROC = ct.WINFUNCTYPE(
            None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD
        )

        class WNDCLASS(ct.Structure):
            _fields_ = [
                ("style", w.UINT), ("lpfnWndProc", self.WNDPROC), ("cbClsExtra", ct.c_int),
                ("cbWndExtra", ct.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR),
            ]

        class MONITORINFO(ct.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT),
                        ("rcWork", w.RECT), ("dwFlags", w.DWORD)]

        class BLENDFUNCTION(ct.Structure):
            _fields_ = [("BlendOp", w.BYTE), ("BlendFlags", w.BYTE),
                        ("SourceConstantAlpha", ct.c_ubyte), ("AlphaFormat", w.BYTE)]

        class BITMAPINFOHEADER(ct.Structure):
            _fields_ = [
                ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
                ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
                ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG),
                ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD),
            ]

        class TOOLINFO(ct.Structure):
            _fields_ = [
                ("cbSize", w.UINT), ("uFlags", w.UINT), ("hwnd", w.HWND),
                ("uId", ct.c_size_t), ("rect", w.RECT), ("hinst", w.HINSTANCE),
                ("lpszText", w.LPWSTR), ("lParam", w.LPARAM),
            ]

        self.WNDCLASS, self.MONITORINFO = WNDCLASS, MONITORINFO
        self.BLENDFUNCTION, self.BITMAPINFOHEADER = BLENDFUNCTION, BITMAPINFOHEADER
        self.TOOLINFO = TOOLINFO

        def declare(library, name, result, *arguments):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments

        P = ct.POINTER
        declare(k, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
        declare(u, "SetThreadDpiAwarenessContext", ct.c_void_p, ct.c_void_p)
        declare(u, "RegisterClassW", w.ATOM, P(WNDCLASS))
        declare(u, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                ct.c_int, ct.c_int, ct.c_int, ct.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
        declare(u, "DefWindowProcW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        declare(u, "DestroyWindow", w.BOOL, w.HWND)
        declare(u, "PostQuitMessage", None, ct.c_int)
        declare(u, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        declare(u, "SendMessageW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        declare(u, "GetMessageW", ct.c_int, P(w.MSG), w.HWND, w.UINT, w.UINT)
        declare(u, "TranslateMessage", w.BOOL, P(w.MSG))
        declare(u, "DispatchMessageW", LRESULT, P(w.MSG))
        declare(u, "SetTimer", ct.c_size_t, w.HWND, ct.c_size_t, w.UINT, ct.c_void_p)
        declare(u, "LoadCursorW", w.HANDLE, w.HINSTANCE, ct.c_void_p)
        declare(u, "FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
        declare(u, "FindWindowExW", w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
        declare(u, "GetWindowRect", w.BOOL, w.HWND, P(w.RECT))
        declare(u, "IsWindowVisible", w.BOOL, w.HWND)
        declare(u, "IsZoomed", w.BOOL, w.HWND)
        declare(u, "GetDpiForWindow", w.UINT, w.HWND)
        declare(u, "MonitorFromWindow", w.HANDLE, w.HWND, w.DWORD)
        declare(u, "GetMonitorInfoW", w.BOOL, w.HANDLE, P(MONITORINFO))
        declare(u, "GetForegroundWindow", w.HWND)
        declare(u, "SetForegroundWindow", w.BOOL, w.HWND)
        declare(u, "GetTopWindow", w.HWND, w.HWND)
        declare(u, "GetWindow", w.HWND, w.HWND, w.UINT)
        declare(u, "GetWindowLongW", w.LONG, w.HWND, ct.c_int)
        declare(u, "GetClassNameW", ct.c_int, w.HWND, w.LPWSTR, ct.c_int)
        declare(u, "SetWindowPos", w.BOOL, w.HWND, w.HWND, ct.c_int, ct.c_int,
                ct.c_int, ct.c_int, w.UINT)
        declare(u, "ShowWindow", w.BOOL, w.HWND, ct.c_int)
        declare(u, "GetDC", w.HDC, w.HWND)
        declare(u, "ReleaseDC", ct.c_int, w.HWND, w.HDC)
        declare(u, "UpdateLayeredWindow", w.BOOL, w.HWND, w.HDC, P(w.POINT), P(w.SIZE),
                w.HDC, P(w.POINT), w.COLORREF, P(BLENDFUNCTION), w.DWORD)
        declare(u, "SetWinEventHook", w.HANDLE, w.DWORD, w.DWORD, w.HMODULE,
                self.EVENTPROC, w.DWORD, w.DWORD, w.DWORD)
        declare(u, "UnhookWinEvent", w.BOOL, w.HANDLE)
        declare(u, "CreatePopupMenu", w.HMENU)
        declare(u, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, ct.c_size_t, w.LPCWSTR)
        declare(u, "DestroyMenu", w.BOOL, w.HMENU)
        declare(u, "TrackPopupMenuEx", ct.c_int, w.HMENU, w.UINT, ct.c_int, ct.c_int,
                w.HWND, ct.c_void_p)
        declare(u, "EndMenu", w.BOOL)
        declare(u, "keybd_event", None, ct.c_ubyte, ct.c_ubyte, w.DWORD, ct.c_size_t)
        declare(u, "GetCursorPos", w.BOOL, P(w.POINT))
        declare(g, "CreateCompatibleDC", w.HDC, w.HDC)
        declare(g, "DeleteDC", w.BOOL, w.HDC)
        declare(g, "CreateDIBSection", w.HBITMAP, w.HDC, P(BITMAPINFOHEADER), w.UINT,
                P(ct.c_void_p), w.HANDLE, w.DWORD)
        declare(g, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ)
        declare(g, "DeleteObject", w.BOOL, w.HGDIOBJ)
        self.dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, w.LPVOID, w.DWORD]

    def _create(self) -> None:
        ct, u = self.ct, self.user32
        # Real pixels for this thread's windows; the tray icons are unaffected.
        u.SetThreadDpiAwarenessContext(ct.c_void_p(-4))  # per monitor, version 2
        instance = self.kernel32.GetModuleHandleW(None)
        self._wndproc = self.WNDPROC(self._on_message)  # must outlive the window
        window_class = self.WNDCLASS()
        window_class.lpfnWndProc = self._wndproc
        window_class.hInstance = instance
        window_class.hCursor = u.LoadCursorW(None, ct.c_void_p(32512))
        window_class.lpszClassName = "GearPulseTaskbarStrip"
        if not u.RegisterClassW(ct.byref(window_class)):
            raise ct.WinError(ct.get_last_error())
        # LAYERED | TOPMOST | TOOLWINDOW | NOACTIVATE: no Alt+Tab entry, no focus.
        self.hwnd = u.CreateWindowExW(
            0x80000 | 0x8 | 0x80 | 0x08000000, "GearPulseTaskbarStrip", "GearPulse",
            0x80000000, 0, 0, 0, 0, None, None, instance, None,
        )
        if not self.hwnd:
            raise ct.WinError(ct.get_last_error())
        # Hover text; ALWAYSTIP | NOPREFIX because the strip is never active.
        self._tip = u.CreateWindowExW(
            0x8, "tooltips_class32", None, 0x80000000 | 0x1 | 0x2,
            0, 0, 0, 0, self.hwnd, None, instance, None,
        )
        self._tool = self.TOOLINFO(
            cbSize=ct.sizeof(self.TOOLINFO), uFlags=0x1 | 0x10,  # IDISHWND | SUBCLASS
            hwnd=self.hwnd, uId=self.hwnd, lpszText="GearPulse",
        )
        u.SendMessageW(self._tip, 0x418, 0, 400)  # TTM_SETMAXTIPWIDTH: allow lines
        u.SendMessageW(self._tip, 0x432, 0, ct.addressof(self._tool))  # TTM_ADDTOOL

    # --- Message loop -------------------------------------------------------

    def run(self) -> None:
        ct, u = self.ct, self.user32
        threading.Thread(target=self._scan_loop, name="GearPulseTaskbarScan", daemon=True).start()
        # Hide without waiting for the next tick when a game comes to the front.
        self._eventproc = self.EVENTPROC(lambda *_event: self._tick())
        hook = u.SetWinEventHook(0x3, 0x3, None, self._eventproc, 0, 0, 0)
        u.SetTimer(self.hwnd, 1, self.TICK_MS, None)
        self._tick()
        message = self.w.MSG()
        while u.GetMessageW(ct.byref(message), None, 0, 0) > 0:
            u.TranslateMessage(ct.byref(message))
            u.DispatchMessageW(ct.byref(message))
        u.UnhookWinEvent(hook)
        self._scan_wanted.set()
        self._scan_now.set()
        if self._failure is not None:
            raise self._failure

    def _on_message(self, hwnd, message, wparam, lparam):
        if message == 0x113:  # WM_TIMER
            self._tick()
            return 0
        if message == 0x21:  # WM_MOUSEACTIVATE
            return 3  # MA_NOACTIVATE
        if message == 0x202:  # WM_LBUTTONUP
            self._menu()(None)
            return 0
        if message == 0x205:  # WM_RBUTTONUP
            self._open_menu()
            return 0
        if message == 0x2:  # WM_DESTROY
            self.user32.PostQuitMessage(0)
            return 0
        return self.user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _tick(self) -> None:
        if self._failure is not None:
            return
        try:
            if self._menu_open:
                self._close_lost_menu()
            if self._stopping.is_set():
                self.user32.DestroyWindow(self.hwnd)
            else:
                self._refresh()
        except Exception as error:  # ctypes callbacks would swallow this
            self._failure = error
            self.user32.DestroyWindow(self.hwnd)

    # --- Placement ----------------------------------------------------------

    def _rect(self, hwnd) -> Rect:
        rect = self.w.RECT()
        self.user32.GetWindowRect(hwnd, self.ct.byref(rect))
        return Rect(rect.left, rect.top, rect.right, rect.bottom)

    def _taskbar(self):
        """Return (taskbar window, its rectangle, tray area rectangle) or None."""
        taskbar = self.user32.FindWindowW("Shell_TrayWnd", None)
        tray = self.user32.FindWindowExW(taskbar, None, "TrayNotifyWnd", None) if taskbar else None
        if not tray or not self.user32.IsWindowVisible(taskbar):
            return None
        return taskbar, self._rect(taskbar), self._rect(tray)

    def _refresh(self) -> None:
        devices, tooltip = self._content()
        found = self._taskbar() if devices else None
        if not devices:
            self._hide()
            return
        if found is None:  # Explorer is restarting or another shell is in use.
            self._hide()
            self._report(False)
            return

        taskbar, bar, tray = found
        monitor = self._monitor(taskbar)
        if not taskbar_is_on_screen(bar, monitor) or self._fullscreen_window(taskbar, monitor):
            self._hide()
            return

        self._scan_wanted.set()
        scale = self.user32.GetDpiForWindow(taskbar) / 96
        look = (tuple(devices), bar.height, scale, taskbar_uses_light_theme(), device_icons.LOW_BATTERY)
        if self._drawn is None or self._drawn[0] != look:
            self._drawn = (look, make_strip_image(*look[:4]))
            self._placed = None
        image = self._drawn[1]
        space = self._space
        if space is None:  # the first look at the taskbar is still running
            return
        if space.tray not in (tray, None):
            # Tray icons came or went and the buttons moved along. Judging the
            # new tray by old buttons would switch the display back and forth.
            self._scan_now.set()
            return
        position = strip_position(bar, tray, space.buttons, image.width)
        if position is None:
            self._hide()
            # Buttons slide to their new place; only believe a second look.
            self._looks_without_room.add(space.number)
            if space.tray is None or len(self._looks_without_room) > 1:
                self._report(False)
            return
        self._looks_without_room.clear()
        if self._placed != position:
            self._paint(image, position)
            self._placed = position
        if not self._visible:
            self.user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            self._visible = True
        self._stay_above(taskbar)
        self._set_tooltip(tooltip)
        self._report(True)

    def _report(self, available: bool) -> None:
        if available != self._available:
            self._available = available
            self._on_available(available)

    def _hide(self) -> None:
        if self._visible:
            self.user32.ShowWindow(self.hwnd, 0)
            self._visible = False

    def _stay_above(self, taskbar) -> None:
        """Windows raises the taskbar when it is clicked; go back on top of it."""
        window = self.user32.GetWindow(taskbar, 3)  # GW_HWNDPREV: next one above
        while window:
            if window == self.hwnd:
                return
            window = self.user32.GetWindow(window, 3)
        # TOPMOST with NOSIZE | NOMOVE | NOACTIVATE
        self.user32.SetWindowPos(self.hwnd, self.w.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)

    def _monitor(self, hwnd) -> Rect:
        info = self.MONITORINFO(cbSize=self.ct.sizeof(self.MONITORINFO))
        self.user32.GetMonitorInfoW(self.user32.MonitorFromWindow(hwnd, 1), self.ct.byref(info))
        area = info.rcMonitor
        return Rect(area.left, area.top, area.right, area.bottom)

    def _fullscreen_window(self, taskbar, monitor: Rect) -> bool:
        """Return whether a window covers the whole screen, taskbar included."""
        u = self.user32
        if self._is_fullscreen(u.GetForegroundWindow(), monitor):
            return True
        # A game on this screen stays visible while another screen has the focus.
        window = u.GetTopWindow(None)
        while window and window != taskbar:
            # TRANSPARENT | TOOLWINDOW | NOACTIVATE marks overlays, not games.
            overlay = u.GetWindowLongW(window, -20) & (0x20 | 0x80 | 0x08000000)
            if not overlay and self._is_fullscreen(window, monitor):
                return True
            window = u.GetWindow(window, 2)  # GW_HWNDNEXT
        return False

    def _is_fullscreen(self, hwnd, monitor: Rect) -> bool:
        u = self.user32
        if not hwnd or not u.IsWindowVisible(hwnd) or not self._rect(hwnd).covers(monitor):
            return False
        # With an auto-hiding taskbar a normal maximized window covers the screen.
        if u.IsZoomed(hwnd) and u.GetWindowLongW(hwnd, -16) & 0xC00000 == 0xC00000:
            return False
        cloaked = self.w.DWORD(0)  # invisible windows of suspended apps
        self.dwmapi.DwmGetWindowAttribute(hwnd, 14, self.ct.byref(cloaked), 4)
        if cloaked.value:
            return False
        name = self.ct.create_unicode_buffer(64)
        u.GetClassNameW(hwnd, name, 64)
        return name.value not in _SHELL_WINDOWS

    # --- Drawing, hover text and menu -----------------------------------------

    def _paint(self, image, position: Tuple[int, int]) -> None:
        from PIL import Image, ImageChops

        ct, u, g = self.ct, self.user32, self.gdi32
        red, green, blue, alpha = image.split()
        pixels = Image.merge("RGBA", (
            ImageChops.multiply(blue, alpha), ImageChops.multiply(green, alpha),
            ImageChops.multiply(red, alpha), alpha,
        )).tobytes()  # Windows wants premultiplied BGRA
        header = self.BITMAPINFOHEADER(
            biSize=ct.sizeof(self.BITMAPINFOHEADER), biWidth=image.width,
            biHeight=-image.height, biPlanes=1, biBitCount=32,
        )
        bits = ct.c_void_p()
        screen = u.GetDC(None)
        memory = g.CreateCompatibleDC(screen)
        bitmap = g.CreateDIBSection(memory, ct.byref(header), 0, ct.byref(bits), None, 0)
        try:
            if not bitmap:
                raise ct.WinError(ct.get_last_error())
            ct.memmove(bits, pixels, len(pixels))
            previous = g.SelectObject(memory, bitmap)
            blend = self.BLENDFUNCTION(0, 0, 255, 1)
            done = u.UpdateLayeredWindow(
                self.hwnd, screen, ct.byref(self.w.POINT(*position)),
                ct.byref(self.w.SIZE(image.width, image.height)), memory,
                ct.byref(self.w.POINT(0, 0)), 0, ct.byref(blend), 2,  # ULW_ALPHA
            )
            error = ct.get_last_error()
            g.SelectObject(memory, previous)
            if not done:
                raise ct.WinError(error)
        finally:
            if bitmap:
                g.DeleteObject(bitmap)
            g.DeleteDC(memory)
            u.ReleaseDC(None, screen)

    def _set_tooltip(self, text: str) -> None:
        if text != self._tip_text:
            self._tip_text = self._tool.lpszText = text
            self.user32.SendMessageW(self._tip, 0x439, 0, self.ct.addressof(self._tool))

    def _open_menu(self) -> None:
        """Show the tray menu's entries; the click makes taking the focus fine."""
        if self._menu_open:
            return
        ct, u = self.ct, self.user32
        items = list(self._menu().items)
        menu = u.CreatePopupMenu()
        for index, item in enumerate(items, start=1):
            if item.text == "- - - -":  # pystray.Menu.SEPARATOR
                u.AppendMenuW(menu, 0x800, 0, None)
            else:
                flags = (0x8 if item.checked else 0) | (0 if item.enabled else 0x1)
                u.AppendMenuW(menu, flags, index, item.text)
        point = self.w.POINT()
        u.GetCursorPos(ct.byref(point))
        self._menu_open, self._menu_had_focus, self._menu_unfocused_ticks = True, False, 0
        try:
            # Without the focus the menu would ignore Esc and clicks elsewhere.
            u.SetForegroundWindow(self.hwnd)
            if u.GetForegroundWindow() != self.hwnd:
                # Windows only lets the program with the latest input take the
                # focus; releasing an unassigned key counts as such an input.
                u.keybd_event(0xFC, 0, 0x2, 0)
                u.SetForegroundWindow(self.hwnd)
            # RIGHTALIGN | BOTTOMALIGN | NONOTIFY | RETURNCMD
            chosen = u.TrackPopupMenuEx(
                menu, 0x8 | 0x20 | 0x80 | 0x100, point.x, point.y, self.hwnd, None
            )
        finally:
            self._menu_open = False
            u.DestroyMenu(menu)
        if chosen > 0:
            items[chosen - 1](None)

    def _close_lost_menu(self) -> None:
        """Never leave a menu behind when another window has the focus."""
        if self.user32.GetForegroundWindow() == self.hwnd:
            self._menu_had_focus, self._menu_unfocused_ticks = True, 0
            return
        self._menu_unfocused_ticks += 1
        if self._menu_had_focus or self._menu_unfocused_ticks * self.TICK_MS >= 5000:
            self.user32.EndMenu()

    # --- Free space on the taskbar ---------------------------------------------

    def _scan_loop(self) -> None:
        """Find the taskbar buttons on an own thread: Explorer may answer slowly."""
        number = 0
        try:
            self.user32.SetThreadDpiAwarenessContext(self.ct.c_void_p(-4))
            with _TaskbarButtons() as buttons:
                while not self._stopping.is_set() and self._failure is None:
                    self._scan_wanted.wait()
                    self._scan_wanted.clear()
                    found = self._taskbar()
                    if found is not None:
                        rects = buttons.read(found[0])
                        if self._taskbar() == found:  # nothing moved meanwhile
                            number += 1
                            self._space = TaskbarSpace(number, found[2], rects)
                    self._scan_now.wait(self.SCAN_SECONDS)
                    self._scan_now.clear()
        except Exception as error:
            log_failure("Taskbar button scan", error)
            # Unknown space: never risk covering the user's taskbar buttons.
            self._space = TaskbarSpace(0, None, [Rect(-sys.maxsize, 0, sys.maxsize, 1)])


_SHELL_WINDOWS = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "GearPulseTaskbarStrip", "XamlExplorerHostIslandWindow", "Windows.UI.Core.CoreWindow",
}


class _TaskbarButtons:
    """Read taskbar button rectangles through Windows UI Automation (COM)."""

    _BUTTON_TYPES = {50000, 50031}  # Button, SplitButton

    def __enter__(self) -> "_TaskbarButtons":
        import ctypes
        import uuid
        from ctypes import wintypes

        self._ct, self._w = ctypes, wintypes
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoCreateInstance.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ]
        self._ole32 = ole32
        ole32.CoInitializeEx(None, 0)  # multithreaded
        guid = lambda text: (ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le)
        self._automation = ctypes.c_void_p()
        self._check(ole32.CoCreateInstance(
            guid("ff48dba4-60ef-4201-aa87-54103eef594e"), None, 1,
            guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), ctypes.byref(self._automation),
        ))
        self._condition = self._get(self._automation, 21, ctypes.c_void_p)  # CreateTrueCondition
        return self

    def __exit__(self, *_error) -> None:
        self._release(self._condition)
        self._release(self._automation)
        self._ole32.CoUninitialize()

    @staticmethod
    def _check(result: int) -> None:
        if result < 0:
            raise OSError(f"UI Automation failed (code {result & 0xFFFFFFFF:#010x}).")

    def _call(self, this, index: int, *arguments) -> int:
        """Call a COM method by its position in the interface's method table."""
        ct = self._ct
        table = ct.cast(this, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        prototype = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *(type(item) for item in arguments))
        return prototype(table[index])(this, *arguments)

    def _get(self, this, index: int, kind, *arguments):
        value = kind()
        pointer = self._ct.cast(self._ct.byref(value), self._ct.c_void_p)
        self._check(self._call(this, index, *arguments, pointer))
        return value

    def _release(self, this) -> None:
        if this:
            self._call(this, 2)  # IUnknown::Release

    def read(self, taskbar) -> List[Rect]:
        ct = self._ct
        rects: List[Rect] = []
        root = self._get(self._automation, 6, ct.c_void_p, ct.c_void_p(taskbar))  # ElementFromHandle
        elements = None
        try:
            # FindAll(TreeScope_Descendants)
            elements = self._get(root, 6, ct.c_void_p, ct.c_int(4), self._condition)
            for index in range(self._get(elements, 3, ct.c_int).value):
                element = self._get(elements, 4, ct.c_void_p, ct.c_int(index))
                try:
                    if self._get(element, 21, ct.c_int).value in self._BUTTON_TYPES:
                        rect = self._get(element, 43, self._w.RECT)
                        rects.append(Rect(rect.left, rect.top, rect.right, rect.bottom))
                except OSError:  # the button disappeared while reading
                    pass
                finally:
                    self._release(element)
        finally:
            self._release(elements)
            self._release(root)
        return rects
