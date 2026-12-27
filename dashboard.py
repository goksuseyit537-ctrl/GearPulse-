"""Optional Windows dashboard. Only the main thread touches Tk."""
import tkinter as tk
import device_icons
from tkinter import ttk

from PIL import Image, ImageTk
from panel_art import BG, CARD, EDGE, INK, MUTED, MINT, CORAL, WIDTH, HEIGHT, card
from pulse import VERSION, LIMITS


class Dashboard:
    def __init__(self, app, refresh, stopping):
        self.app, self.refresh, self.stopping = app, refresh, stopping
        self.last = None
        self.images = []
        self.root = root = tk.Tk()
        root.title(f"GearPulse  {VERSION}")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", root.withdraw)
        root.bind("<Escape>", lambda _: root.withdraw())
        root.bind("<F5>", self.request)
        root.resizable(False, True)
        self.icon = ImageTk.PhotoImage(app.badge)
        root.iconphoto(True, self.icon)

        def row(pad):
            frame = tk.Frame(root, bg=BG)
            frame.pack(fill="x", padx=20, pady=pad)
            return frame

        def label(parent, text, size, color=MUTED, bold=False):
            return tk.Label(parent, bg=BG, fg=color, text=text,
                            font=("Segoe UI", -size, "bold" if bold else "normal"))

        def button(parent, text, command, accent=False):
            return tk.Button(parent, text=text, command=command, cursor="hand2",
                             bg=MINT if accent else EDGE, fg=BG if accent else INK,
                             activebackground=INK, activeforeground=BG, bd=0,
                             padx=14, pady=7, font=("Segoe UI", -13, "bold"))

        top = row((16, 0))
        label(top, "Gear", 26, INK, True).pack(side="left")
        label(top, "Pulse", 26, MINT, True).pack(side="left")
        label(top, f"  /   {VERSION}", 12).pack(side="left")
        button(top, "Refresh", self.request, True).pack(side="right")
        self.summary = label(row((6, 14)), "Reading Bluetooth devices…", 14, INK)
        self.summary.pack(side="left")

        controls = row((0, 12))
        label(controls, "DEVICES", 11, MINT, True).pack(side="left")
        label(controls, "Battery trend  ·  up to 1 hour", 12).pack(side="right")
        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=(20, 6))
        self.canvas = tk.Canvas(body, width=WIDTH, height=HEIGHT * 3, bg=BG,
                                highlightthickness=0, yscrollincrement=28)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", expand=True, fill="both")
        root.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-3 if e.delta > 0 else 3, "units"))
        root.bind("<Next>", lambda e: self.canvas.yview_scroll(1, "pages"))
        root.bind("<Prior>", lambda e: self.canvas.yview_scroll(-1, "pages"))

        settings = row((12, 6))
        label(settings, "Warn at", 13, INK).pack(side="left")
        self.limit = ttk.Combobox(settings, values=[f"{n}%" for n in LIMITS],
                                   width=5, state="readonly", font=("Segoe UI", -14))
        self.limit.current(LIMITS.index(app.prefs.threshold))
        self.limit.pack(side="left", padx=8)
        self.limit.bind("<<ComboboxSelected>>", self.configure)
        self.mute = button(settings, "Mute alerts", self.toggle_mute)
        self.mute.pack(side="left", padx=4)
        button(settings, "Hide to tray", root.withdraw).pack(side="right")
        bottom = row((3, 16))
        self.launch = tk.BooleanVar(value=app.prefs.show_at_launch)
        tk.Checkbutton(bottom, text="Show at launch", bg=BG, fg=INK, activebackground=BG,
                       activeforeground=INK, selectcolor=CARD, variable=self.launch,
                       command=self.configure, font=("Segoe UI", -12)).pack(side="left")
        self.stamp = label(bottom, "", 12)
        self.stamp.pack(side="right")
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight() - 2 * HEIGHT)
        root.geometry(f"{root.winfo_reqwidth()}x{min(root.winfo_reqheight(), root.winfo_screenheight()-95)}")
        self.poll()

    def request(self, event=None):
        self.stamp.config(text="Refreshing…")
        self.refresh.set()

    def toggle_mute(self):
        self.app.muted = not self.app.muted
        self.mute.config(text="Resume alerts" if self.app.muted else "Mute alerts")
        self.last = None
        self.refresh.set()

    def configure(self, event=None):
        prefs = self.app.prefs
        prefs.threshold = LIMITS[self.limit.current()]
        prefs.show_at_launch = self.launch.get()
        device_icons.LOW_BATTERY = prefs.threshold
        prefs.save()
        self.last = None
        self.refresh.set()

    def poll(self):
        if self.stopping.is_set():
            self.root.destroy()
            return
        if self.app.open_panel.is_set():
            self.app.open_panel.clear()
            self.root.deiconify()
            self.root.lift()
        if self.root.state() == "normal":
            self.render()
        self.root.after(250, self.poll)

    def render(self):
        app = self.app
        with app.lock:
            session = app.session
            if self.last == session.revision:
                return
            self.last = session.revision
            devices, status = app._shown
            rows = [(item, session.readings(key)) for key, item in devices.items()]
            updated, nearby = session.updated, app.include_nearby
            extras = app.extras if not status else ()
        limit = app.prefs.threshold
        rows.sort(key=lambda r: (101 if r[0][1] is None else r[0][1], r[0][0].casefold()))
        low = sum(item[1] is not None and item[1] <= limit for item, _ in rows)
        mode = "Connected + nearby" if nearby else "Connected"
        self.summary.config(text=f"{mode}   {len(rows)}     /     Low battery   {low}"
                            + ("     /     Alerts muted" if app.muted else ""))
        self.stamp.config(text=("Preferences not saved" if not app.prefs.saved else
                                f"Updated  {updated}" if updated else "Starting…"),
                          fg=MUTED if app.prefs.saved else CORAL)
        canvas = self.canvas
        canvas.delete("all")
        self.images.clear()
        for i, (item, points) in enumerate(rows):
            bitmap = card(item, points, limit).resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
            self.images.append(ImageTk.PhotoImage(bitmap))
            canvas.create_image(0, i * HEIGHT, anchor="nw", image=self.images[-1])
        offset = len(rows) * HEIGHT
        for name, description in extras:
            canvas.create_rectangle(0, offset, WIDTH - 2, offset + 54, fill=CARD, outline=EDGE)
            canvas.create_text(16, offset + 27, anchor="w", text=name[:40] + ("..." if len(name) > 40 else ""),
                               font=("Segoe UI", -14, "bold"), fill=INK, width=328)
            canvas.create_text(WIDTH - 16, offset + 27, anchor="e", text=description,
                               font=("Segoe UI", -13), fill=MUTED)
            offset += 60
        if not rows and not extras:
            title = status or ("No devices found" if updated else "Checking Bluetooth…")
            canvas.create_text(WIDTH // 2, 44, text=title, fill=INK, font=("Segoe UI", -19, "bold"))
            if updated:
                hint = "Try Refresh or check Bluetooth in Windows Settings." if status else (
                    "Connect a paired Bluetooth device in Windows, then press F5.")
                canvas.create_text(WIDTH // 2, 80, text=hint, fill=MUTED, font=("Segoe UI", -14))
        canvas.configure(scrollregion=(0, 0, WIDTH, max(HEIGHT, offset)))
