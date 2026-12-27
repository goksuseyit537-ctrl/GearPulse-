import ctypes, json, os, subprocess, sys, time, winreg, traceback
from ctypes import wintypes as w
ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
from PIL import ImageGrab
import winreg
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
import taskbar_strip as T
u = ctypes.WinDLL("user32")
u.FindWindowW.restype = u.GetForegroundWindow.restype = u.FindWindowExW.restype = w.HWND
OUT = os.path.join(root, "shots"); os.makedirs(OUT, exist_ok=True)
DEV = {"A": ("WH-1000XM5", 46, "headset"), "B": ("SteelSeries Aerox 3", 80, "mouse")}
ALL = {**DEV, "C": ("Keyboard", 15, "keyboard"), "D": ("Controller", 100, "controller"), "E": ("Phone", 63, "phone"), "F": ("Speaker", None, "speaker")}
def devices(d):
    p = os.path.join(root, "proof", "devices.json"); open(p + ".t", "w").write(json.dumps(d)); os.replace(p + ".t", p)
def rect(h):
    r = w.RECT(); u.GetWindowRect(h, ctypes.byref(r)); return T.Rect(r.left, r.top, r.right, r.bottom)
def bar(): return rect(u.FindWindowW("Shell_TrayWnd", None))
def strip():
    h = u.FindWindowW("GearPulseTaskbarStrip", None)
    return (rect(h), bool(u.IsWindowVisible(h))) if h else None
def shot(name, up=0, width=700):
    b = bar(); im = ImageGrab.grab()
    im.crop((max(0, b.right - width), max(0, b.top - up), b.right, b.bottom)).save(f"{OUT}/{name}.png")
    im.save(f"{OUT}/{name}-full.png"); print("SHOT", name, "bar", b, "strip", strip(), "fg", cls(u.GetForegroundWindow()))
def cls(h):
    b = ctypes.create_unicode_buffer(99); u.GetClassNameW(w.HWND(h), b, 99); return b.value
def click(x, y, right=False):
    u.SetCursorPos(int(x), int(y)); time.sleep(.3)
    for f in ((8, 16) if right else (2, 4)): u.mouse_event(f, 0, 0, 0, 0); time.sleep(.05)
def esc(): u.keybd_event(27, 0, 0, 0); u.keybd_event(27, 0, 2, 0)
def theme(light):
    k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
    for n in ("SystemUsesLightTheme", "AppsUseLightTheme"): winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, int(light))
    res = ctypes.c_size_t()
    u.SendMessageTimeoutW(w.HWND(0xffff), 0x1A, 0, ctypes.c_wchar_p("ImmersiveColorSet"), 2, 2000, ctypes.byref(res)); time.sleep(4)
def start(path): return subprocess.Popen([sys.executable, os.path.join(root, "proof", "fake_app.py"), path])
def promote():
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings"); i = 0; n = 0
        while True:
            try: s = winreg.EnumKey(k, i)
            except OSError: break
            i += 1
            with winreg.OpenKey(k, s, 0, winreg.KEY_ALL_ACCESS) as q:
                if "python" in str(winreg.QueryValueEx(q, "ExecutablePath")[0]).lower(): winreg.SetValueEx(q, "IsPromoted", 0, winreg.REG_DWORD, 1); n += 1
        print("promoted", n)
    except OSError as e: print("promote", e)
def mopen():
    h = u.FindWindowW("#32768", None); return bool(h and u.IsWindowVisible(w.HWND(h)))
def step(f):
    try: f()
    except Exception: traceback.print_exc()

print(sys.getwindowsversion(), "screen", u.GetSystemMetrics(0), u.GetSystemMetrics(1))
class DM(ctypes.Structure): _fields_ = [("n", ctypes.c_wchar * 32), ("v", w.WORD * 2), ("size", w.WORD), ("ex", w.WORD), ("f", w.DWORD), ("u", ctypes.c_byte * 16), ("x5", ctypes.c_short * 5), ("form", ctypes.c_wchar * 32), ("lp", w.WORD), ("bpp", w.DWORD), ("W", w.DWORD), ("H", w.DWORD), ("rest", w.DWORD * 10)]
def res():
    d = DM(); d.size = ctypes.sizeof(DM); i = 0; best = None
    while u.EnumDisplaySettingsW(None, i, ctypes.byref(d)):
        i += 1
        if d.W <= 1920 and (best is None or d.W * d.H > best[0] * best[1]): best = (d.W, d.H)
    print("best mode", best); d.W, d.H = best; d.f = 0x180000; print("set mode", u.ChangeDisplaySettingsW(ctypes.byref(d), 0)); time.sleep(5)
step(res)
if cls(u.GetForegroundWindow()) == "Windows.UI.Core.CoreWindow": esc(); time.sleep(2)
theme(False)
def info():
    h = u.FindWindowW("Shell_TrayWnd", None); tray = rect(u.FindWindowExW(w.HWND(h), None, "TrayNotifyWnd", None))
    with T._TaskbarButtons() as b:
        t = time.time(); r = b.read(h); print("bar", bar(), "tray", tray, "scan s", round(time.time() - t, 3)); print("buttons", r)
        print("END", T.strip_position(bar(), tray, r, 118))
step(info); shot("00-empty")
devices(DEV)
def before():
    p = start(os.path.join(root, "base")); time.sleep(6); promote(); time.sleep(3); shot("01-before"); p.kill(); time.sleep(1)
step(before)
p = start(root); time.sleep(7); promote(); time.sleep(3)
u.SetCursorPos(300, 300)
shot("02-after"); step(info)
def hover():
    r = strip()[0]; u.SetCursorPos(r.left + 20, (r.top + r.bottom) // 2 - 3); time.sleep(.2); u.SetCursorPos(r.left + 22, (r.top + r.bottom) // 2); time.sleep(1.5); shot("03-hover", 80)
step(hover)
def menu():
    r = strip()[0]; click(r.left + 20, (r.top + r.bottom) // 2, True); time.sleep(1.5); shot("04-menu", 160); print("MENU open", mopen(), "fg", cls(u.GetForegroundWindow())); esc(); time.sleep(1); print("MENU after Esc", mopen())
    click(r.left + 20, (r.top + r.bottom) // 2, True); time.sleep(1); a = mopen(); click(r.left - 25, r.top + 24); time.sleep(1); print("MENU reopened", a, "after click elsewhere", mopen())
step(menu)
def raised():
    b = bar(); r = strip()[0]; click(r.left - 25, b.top + 24); time.sleep(1); u.SetCursorPos(300, 300); time.sleep(.5); shot("05-taskbar-clicked")
step(raised)
def many(): devices(ALL); time.sleep(3); shot("06-all-types")
step(many)
def lighttheme(): theme(True); shot("07-light"); theme(False)
step(lighttheme)
devices(DEV)
GAME = '''
import tkinter as tk, sys
r=tk.Tk(); r.overrideredirect(True); r.geometry(f"{r.winfo_screenwidth()}x{r.winfo_screenheight()}+0+0"); r.configure(bg="#224466"); r.attributes("-topmost", sys.argv[1]=="1")
r.after(500, lambda: (r.lift(), r.focus_force())); r.after(12000, r.destroy); r.mainloop()'''
def game(top):
    g = subprocess.Popen([sys.executable, "-c", GAME, top]); time.sleep(3); f1 = u.GetForegroundWindow()
    d = dict(DEV); d["A"] = ("WH-1000XM5", 45, "headset"); devices(d); time.sleep(4)
    shot("08-fullscreen-" + top); print("FULLSCREEN topmost", top, "strip visible:", strip()[1], "focus kept:", f1 == u.GetForegroundWindow(), cls(f1)); g.wait(); time.sleep(2); print("AFTER GAME strip visible", strip()[1])
step(lambda: game("0")); step(lambda: game("1"))
devices(DEV)
def crowded():
    ps = [subprocess.Popen([sys.executable, "-c", f"import tkinter as t,ctypes;ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('x.{i}');r=t.Tk();r.title('App {i}');r.geometry('200x100+50+50');r.after(25000,r.destroy);r.mainloop()"]) for i in range(40)]
    time.sleep(12); promote(); time.sleep(2); shot("09-crowded"); step(info)
    for q in ps: q.kill()
    time.sleep(6); shot("10-room-again")
step(crowded)
def dpi():
    # Undocumented per-display scaling request used by the Settings app.
    class L(ctypes.Structure): _fields_ = [("a", w.DWORD), ("b", w.LONG)]
    class P(ctypes.Structure): _fields_ = [("x", ctypes.c_byte * 72)]
    class M(ctypes.Structure): _fields_ = [("x", ctypes.c_byte * 64)]
    np, nm = w.UINT(), w.UINT(); u.GetDisplayConfigBufferSizes(2, ctypes.byref(np), ctypes.byref(nm))
    ps, ms = (P * np.value)(), (M * nm.value)(); print("query", u.QueryDisplayConfig(2, ctypes.byref(np), ps, ctypes.byref(nm), ms, None))
    raw = bytes(ps[0].x)
    class S(ctypes.Structure): _fields_ = [("type", ctypes.c_int), ("size", w.UINT), ("ad", ctypes.c_byte * 8), ("id", w.UINT), ("rel", ctypes.c_int)]
    for rel in (2, 1):
        s = S(-4, ctypes.sizeof(S), (ctypes.c_byte * 8).from_buffer_copy(raw[:8]), int.from_bytes(raw[8:12], "little"), rel)
        r = u.DisplayConfigSetDeviceInfo(ctypes.byref(s)); print("set scale", rel, r)
        if r == 0: break
    time.sleep(6); print("dpi", u.GetDpiForWindow(w.HWND(u.FindWindowW("Shell_TrayWnd", None)))); shot("11-scaled", 0, 900)
step(dpi)
class ABD(ctypes.Structure): _fields_ = [("cb", w.DWORD), ("h", w.HWND), ("m", w.UINT), ("e", w.UINT), ("rc", w.RECT), ("lp", w.LPARAM)]
def hidebar(on):
    a = ABD(); a.cb = ctypes.sizeof(ABD); a.h = u.FindWindowW("Shell_TrayWnd", None); a.lp = on; ctypes.windll.shell32.SHAppBarMessage(10, ctypes.byref(a)); time.sleep(4)
def autohide():
    q = subprocess.Popen([sys.executable, "-c", "import tkinter as t;r=t.Tk();r.title('Max');r.state('zoomed');r.after(20000,r.destroy);r.mainloop()"]); time.sleep(2)
    u.SetCursorPos(300, 300); hidebar(1); print("AUTOHIDE away: bar", bar(), "strip", strip())
    u.SetCursorPos(300, u.GetSystemMetrics(1) - 30); [(u.mouse_event(1, 0, 4, 0, 0), time.sleep(.05)) for _ in range(20)]; time.sleep(3); shot("12-autohide-hovered"); u.SetCursorPos(300, 300); hidebar(0); q.kill()
step(autohide)
def left():
    k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"); winreg.SetValueEx(k, "TaskbarAl", 0, winreg.REG_DWORD, 0); time.sleep(9); shot("13-left-aligned", 0, 1900)
step(left)
def explorer():
    subprocess.run("taskkill /f /im explorer.exe", shell=True); time.sleep(3); print("EXPLORER gone strip", strip())
    if not u.FindWindowW("Shell_TrayWnd", None): subprocess.Popen("explorer.exe")
    time.sleep(15); promote(); time.sleep(2); shot("14-explorer-restarted")
step(explorer)
def quit():
    r = strip()[0]; click(r.left + 20, (r.top + r.bottom) // 2, True); time.sleep(1); u.keybd_event(0x26, 0, 0, 0); u.keybd_event(0x26, 0, 2, 0); time.sleep(.3); u.keybd_event(13, 0, 0, 0); u.keybd_event(13, 0, 2, 0); time.sleep(4); print("QUIT exit code", p.poll())
step(quit)
print("alive", p.poll()); p.kill()
log = os.path.join(os.environ["LOCALAPPDATA"], "GearPulse", "gearpulse.log")
print("LOG", open(log).read() if os.path.exists(log) else "none")
