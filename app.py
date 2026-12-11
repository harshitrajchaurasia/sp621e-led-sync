"""BeamingLYT / SP621E RGBIC strip controller for Windows, Linux and macOS.

Manual control, music sync (system audio loopback) and screen sync (dominant screen colour).
Usage:  python app.py [BLE_ADDRESS] [--tray]
--tray starts hidden in the system tray (minimised where there is no tray; used by autostart).
Close the phone app first: the controller accepts only one Bluetooth connection.
"""
import asyncio
import itertools
import json
import logging
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, ttk

from bleak import BleakClient, BleakScanner
from PIL import Image, ImageDraw, ImageTk

import sync


FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
POWER, EFFECT, BRIGHT, SPEED, LENGTH, COLOR = 0x62, 0x63, 0x66, 0x67, 0x68, 0x69
SOLID = 0xBE
RAINBOW, RAINBOW_SPEED = 0x8E, 2  # "Gradient": smooth colour flow along the strip (looks best)


def effect_names():
    """Built-in controller effects 0x01..0x8E, generated in uniled's BANLANX2_EFFECTS_RGB order."""
    c = ["Red", "Green", "Blue", "Yellow", "Cyan", "Purple", "White"]
    pairs = [f"{a}/{b}" for a, b in itertools.combinations(c, 2)]
    n = ["Rainbow", "Rainbow Meteor", "Rainbow Stars", "Rainbow Spin"]
    n += [f"Fire {x}" for x in ["Red/Yellow", "Red/Purple", "Green/Yellow", "Green/Cyan", "Blue/Purple", "Blue/Cyan"]]
    n += [f"Comet {x}" for x in c] + [f"Meteor {x}" for x in c] + [f"Gradual Snake {p}" for p in pairs]
    n += [f"Wave {x}" for x in c] + [f"Wave {p}" for p in pairs] + [f"Stars {x}" for x in c]
    n += [f"Background Stars {x}" for x in c[:6]]
    n += [f"Background Stars {x if x == 'White' else x + '/White'}" for x in c]
    n += [f"Breath {x}" for x in c] + [f"Stacking {x}" for x in c]
    n += ["Stack Full Colour"] + [f"Stack {a}/{b}" for a, b in zip(c, c[1:])]
    n += ["Snake Red/Blue/White", "Snake Green/Yellow/White", "Snake Red/Green/White",
          "Snake Red/Yellow", "Snake Red/White", "Snake Green/White"]
    n += [f"Comet Spin {x}" for x in c] + [f"Dot Spin {x}" for x in c] + [f"Segment Spin {x}" for x in c]
    n += ["Gradient"]
    return {SOLID: "Solid colour", **dict(enumerate(n, start=1))}


EFFECTS = effect_names()
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
CONFIG = Path(os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "beaminglyt.json"
LOGIN_FILE = (Path.home() / "Library/LaunchAgents/io.github.sp621e-led-sync.plist" if MAC
              else Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart/beaminglyt.desktop")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "BeamingLYT"
INSTANCE_PORT = 47621  # loopback single-instance guard
LOG = CONFIG.with_suffix(".log")
log = logging.getLogger("beaminglyt")


def pkt(cmd, *data):
    """BanlanX v2 frame: A0 <cmd> <len> <data...> (no checksum)."""
    return bytes([0xA0, cmd, len(data), *data])


def color(r, g, b, level=255):
    return pkt(COLOR, int(r), int(g), int(b), int(level))


def fast_link(client):
    """Windows relaxes the BLE connection interval a few seconds after connecting (~8 writes/s,
    120 ms). Ask for throughput-optimised parameters (Windows 11 22H2+). Returns the request handle."""
    if not WIN:  # BlueZ / CoreBluetooth pick their own interval; the paced loop below copes either way
        return None
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters as P

        return client._backend._requester.request_preferred_connection_parameters(P.throughput_optimized)
    except Exception as e:  # ponytail: private bleak attribute; worst case we stay on the slow link
        log.info("ble: fast link unavailable: %r", e)


class Strip:
    """Owns the BLE connection on a background asyncio thread; auto-reconnects.
    send() is thread-safe and keeps only the newest packet per command, so fast
    sync loops never build a backlog."""

    def __init__(self, address=None):
        self.address = address
        self.status = "starting"
        self._pending = {}
        self._lock = threading.Lock()
        self._loop = asyncio.new_event_loop()
        self._wake = asyncio.Event()
        threading.Thread(target=self._loop.run_until_complete, args=(self._run(),), daemon=True).start()

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, s):
        self._status = s
        log.info("ble: %s", s)

    def send(self, packet):
        if packet[1] != COLOR:
            log.info("queue %s", packet.hex(" "))
        with self._lock:
            self._pending.pop(packet[1], None)  # re-insert so order follows latest send
            self._pending[packet[1]] = packet
        self._loop.call_soon_threadsafe(self._wake.set)

    def _match(self, d, adv):
        if self.address:
            return d.address.upper() == self.address.upper()
        name = (d.name or adv.local_name or "").upper()
        return name.startswith(("SP6", "BEAMINGLYT"))

    async def _run(self):
        while True:
            try:
                self.status = "searching..."
                dev = await BleakScanner.find_device_by_filter(self._match, timeout=10)
                if not dev:
                    self.status = "not found: close phone app / turn off phone Bluetooth"
                    continue
                self.status = "connecting..."
                async with BleakClient(dev) as c:
                    fast = fast_link(c)  # keep reference: releasing it reverts the link to slow
                    sent = 0
                    self.status = f"connected: {dev.name} {dev.address}"
                    while c.is_connected:
                        try:
                            await asyncio.wait_for(self._wake.wait(), 0.5)
                        except TimeoutError:
                            pass
                        self._wake.clear()
                        with self._lock:
                            batch, self._pending = list(self._pending.values()), {}
                        for p in batch:
                            # Measured: unpaced no-response writes queue in Windows, lag grows to seconds,
                            # then writes fail "Unreachable". Colours: no response, paced ~45/s (fast link),
                            # every 8th confirmed so a backlog can never build. Others: confirmed.
                            # send() coalescing means the newest colour always goes next.
                            if p[1] == COLOR:
                                sent += 1
                                await c.write_gatt_char(FFE1, p, sent % 8 == 0)
                                if sent % 8:  # a confirmed write already waited ~40 ms: sleeping too = visible hitch
                                    await asyncio.sleep(0.02)
                            else:
                                await c.write_gatt_char(FFE1, p, True)
                self.status = "disconnected, retrying"
            except Exception as e:
                log.exception("ble loop")
                self.status = f"error: {e!r}, retrying"
                await asyncio.sleep(2)


def autostart_argv():
    if getattr(sys, "frozen", False):  # packaged app
        return [sys.executable, "--tray"]
    py = Path(sys.executable)
    if WIN:
        py = py.with_name("pythonw.exe")  # no console window
    return [str(py), str(Path(__file__).resolve()), "--tray"]


def autostart_cmd():
    return " ".join(f'"{a}"' for a in autostart_argv()[:-1]) + " --tray"


def autostart_enabled():
    if not WIN:
        return LOGIN_FILE.exists()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
        return True
    except FileNotFoundError:
        return False


def set_autostart(on):
    """Windows: HKCU Run key. Linux: XDG autostart .desktop. macOS: LaunchAgent plist."""
    if not WIN:
        if not on:
            LOGIN_FILE.unlink(missing_ok=True)
            return
        LOGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
        if MAC:
            import plistlib
            LOGIN_FILE.write_bytes(plistlib.dumps({"Label": LOGIN_FILE.stem, "ProgramArguments": autostart_argv(),
                                                   "RunAtLoad": True}))
        else:
            LOGIN_FILE.write_text(f"[Desktop Entry]\nType=Application\nName=BeamingLYT\nExec={autostart_cmd()}\n"
                                  "X-GNOME-Autostart-enabled=true\n")
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_cmd())
        elif autostart_enabled():
            winreg.DeleteValue(k, RUN_NAME)


def tray_image():
    img = Image.new("RGBA", (64, 64))
    d = ImageDraw.Draw(img)
    for i, c in enumerate(["#ff3b3b", "#3bff6b", "#3b8bff", "#ffd23b"]):
        d.pieslice((4, 4, 60, 60), i * 90, i * 90 + 90, fill=c)
    return img


class NoTray:
    """Stand-in when there is no tray icon (macOS, Linux desktops without one)."""
    title = ""

    def update_menu(self):
        pass

    def stop(self):
        pass


def first_instance(on_second):
    """Two copies would fight over the strip's single BLE connection. A second launch (Start menu while the
    autostarted copy sits in the tray) pokes the first over loopback, which shows its window, then exits."""
    import socket
    try:
        socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=0.5).close()
        return False
    except OSError:
        pass
    srv = socket.socket()
    srv.bind(("127.0.0.1", INSTANCE_PORT))  # ponytail: fixed port; a stranger on it = we exit, change port then
    srv.listen()

    def serve():
        while True:
            srv.accept()[0].close()
            on_second()

    threading.Thread(target=serve, daemon=True, name="instance").start()
    return True


def self_check():
    """`BeamingLYT.exe --check`: every lazily imported dependency resolves in the frozen build (exit code 0/1)."""
    try:
        if WIN:  # before soundcard: it sets the thread's COM mode, dxcam's import then fails (as in music_loop)
            import dxcam  # noqa: F401
        import bleak, mss, soundcard  # noqa: F401  (BLE, screen + audio capture)
        from PIL import ImageTk  # noqa: F401
        if WIN:
            from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters  # noqa: F401
        if WIN and not os.environ.get("CI"):  # CI runners have no audio device
            soundcard.default_speaker()
        log.info("check ok")
        return 0
    except Exception:
        log.exception("check failed")
        return 1


def main():
    logging.basicConfig(filename=LOG, level=logging.INFO, format="%(asctime)s %(threadName)s %(message)s")
    log.info("start %s", sys.argv)
    if "--check" in sys.argv:
        sys.exit(self_check())
    calls = queue.Queue()  # tray/instance threads -> tk thread
    if not first_instance(lambda: calls.put(lambda: show())):
        log.info("already running: showed the existing window")
        return
    args = [a for a in sys.argv[1:] if a != "--tray"]
    strip = Strip(args[0] if args else None)
    try:
        saved = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        saved = {}
    cfg = {**sync.DEFAULTS, **saved.get("sync", {})}  # live-tuned; sync loops read it every frame
    settings = {"level": saved.get("level", 255), "mode": saved.get("mode", "manual"),
                "effect": saved.get("effect", RAINBOW), "rgb": saved.get("rgb", [255, 255, 255]),
                "stop": None, "sync": "", "dirty": False}

    root = tk.Tk()
    root.title("BeamingLYT")
    root.iconphoto(True, ImageTk.PhotoImage(tray_image(), master=root))  # taskbar/title icon instead of Tk's feather
    root.resizable(False, False)
    root.report_callback_exception = lambda *exc: log.error("ui callback", exc_info=exc)
    f = ttk.Frame(root, padding=12)
    f.grid()

    status = tk.StringVar()
    ttk.Label(f, textvariable=status, width=64).grid(row=0, column=0, columnspan=4, sticky="w")

    ttk.Button(f, text="On", command=lambda: strip.send(pkt(POWER, 1))).grid(row=1, column=0, pady=6, sticky="we")
    ttk.Button(f, text="Off", command=lambda: strip.send(pkt(POWER, 0))).grid(row=1, column=1, pady=6, sticky="we")

    def pick():
        rgb, _ = colorchooser.askcolor(color="#%02x%02x%02x" % tuple(settings["rgb"]), title="Strip colour")
        if rgb:
            settings["rgb"] = list(rgb)
            effect_name.set(EFFECTS[SOLID])
            on_effect()

    ttk.Button(f, text="Solid colour...", command=pick).grid(row=1, column=2, columnspan=2, sticky="we")

    def on_bright(v):
        settings["level"] = int(float(v))
        settings["dirty"] = True
        strip.send(pkt(BRIGHT, settings["level"]))

    bright_name = ttk.Label(f, text="Brightness", width=16)
    bright_name.grid(row=2, column=0, sticky="w")
    b = ttk.Scale(f, from_=1, to=255, length=320,
                  command=lambda v: (on_bright(v), bright_name.config(text=f"Brightness  {round(float(v) / 2.55)} %")))
    b.set(settings["level"])
    b.grid(row=2, column=1, columnspan=3, sticky="we")

    # built-in effects run on the controller itself (smooth, no PC load); picking one leaves sync modes
    by_name = {v: k for k, v in EFFECTS.items()}
    ttk.Label(f, text="Effect").grid(row=3, column=0, sticky="w")
    effect_name = tk.StringVar(value=EFFECTS.get(settings["effect"], EFFECTS[RAINBOW]))
    cb = ttk.Combobox(f, textvariable=effect_name, values=list(EFFECTS.values()), state="readonly", width=30, height=25)
    cb.grid(row=3, column=1, columnspan=3, sticky="we", pady=2)

    def on_effect(*_):
        settings["effect"] = by_name[effect_name.get()]
        set_mode("manual")  # manual mode applies settings["effect"]

    cb.bind("<<ComboboxSelected>>", on_effect)

    def setting_slider(row, label, key, lo, hi, cmd):
        def on(v):
            cfg[key] = round(float(v))
            settings["dirty"] = True
            strip.send(pkt(cmd, cfg[key]))

        name = ttk.Label(f, text=label, width=16)
        name.grid(row=row, column=0, sticky="w")
        s = ttk.Scale(f, from_=lo, to=hi, length=320, command=lambda v: (on(v), name.config(text=f"{label}  {cfg[key]}")))
        s.set(cfg[key])
        s.grid(row=row, column=1, columnspan=3, sticky="we")
        return s

    speed = setting_slider(4, "Speed", "speed", 1, 10, SPEED)  # also paces Colour fade
    setting_slider(5, "Length", "length", 1, 150, LENGTH)  # effect pattern length

    mode = tk.StringVar(value=settings["mode"])

    def set_mode(m=None):
        if m:
            mode.set(m)
        if settings["stop"]:
            settings["stop"].set()
            settings["stop"] = None
        settings["sync"] = ""
        m = settings["mode"] = mode.get()
        settings["dirty"] = True
        icon.update_menu()  # refresh radio ticks
        if m == "manual":  # (re)apply the chosen effect, e.g. after leaving a sync mode
            n = settings["effect"]
            strip.send(pkt(EFFECT, n))
            if n == SOLID:
                strip.send(color(*settings["rgb"], settings["level"]))
            return
        strip.send(pkt(EFFECT, SOLID))
        stop = settings["stop"] = threading.Event()

        def run():
            try:
                send = lambda rgb: strip.send(color(*rgb, settings["level"]))
                loops = {"music": sync.music_loop, "screen": sync.screen_loop, "av": sync.av_loop, "fade": sync.fade_loop}
                loops[m](send, stop, cfg)
            except Exception as e:
                log.exception("%s sync", m)
                settings["sync"] = f"{m} sync failed: {e!r}"

        threading.Thread(target=run, daemon=True).start()

    mf = ttk.LabelFrame(f, text="Mode", padding=6)
    mf.grid(row=6, column=0, columnspan=4, sticky="we", pady=(10, 0))
    modes = [("Effect", "manual"), ("Music sync", "music"), ("Screen sync", "screen"),
             ("Music + Screen", "av"), ("Colour fade", "fade")]
    for i, (label, value) in enumerate(modes):
        ttk.Radiobutton(mf, text=label, value=value, variable=mode, command=set_mode).grid(row=0, column=i, padx=6)

    def rainbow():  # preset: Gradient at speed 2
        speed.set(RAINBOW_SPEED)
        effect_name.set(EFFECTS[RAINBOW])
        on_effect()

    ttk.Button(mf, text="Rainbow", command=rainbow).grid(row=0, column=5, padx=6)

    # live tuning: loops read cfg every frame, so no restart needed
    tf = ttk.LabelFrame(f, text="Sync tuning", padding=6)
    tf.grid(row=7, column=0, columnspan=4, sticky="we", pady=(10, 0))

    def tune(key, cast=float):
        def on(v):
            cfg[key] = cast(v)
            settings["dirty"] = True
        return on

    def combo(row, label, key, values):
        ttk.Label(tf, text=label).grid(row=row, column=0, sticky="w")
        var = tk.StringVar(value=cfg[key])
        cb = ttk.Combobox(tf, textvariable=var, values=values, state="readonly", width=12)
        cb.bind("<<ComboboxSelected>>", lambda _: tune(key, str)(var.get()))
        cb.grid(row=row, column=1, sticky="w", pady=2)
        resets.append(lambda: (var.set(sync.DEFAULTS[key]), tune(key, str)(sync.DEFAULTS[key])))

    def slider(row, label, key, lo, hi):
        name = ttk.Label(tf, text=label, width=22)  # fixed: a changing number must not shift the slider
        name.grid(row=row, column=0, sticky="w")
        on = tune(key)
        fmt = "{:.2f}" if hi <= 3 else "{:.0f}"

        def show_value(v):
            on(v)
            name.config(text=f"{label}  {fmt.format(float(v))}")

        s = ttk.Scale(tf, from_=lo, to=hi, length=260, command=show_value)
        s.set(cfg[key])
        s.grid(row=row, column=1, sticky="we", pady=2)
        resets.append(lambda: s.set(sync.DEFAULTS[key]))  # set() fires tune()
        return s

    resets = []
    combo(0, "Screen style", "screen_style", ["vibrant", "average"])
    combo(1, "Music style", "music_style", ["visualizer", "auto", "spectrum", "energy"])
    smooth_s = slider(2, "Screen smoothing", "smooth_ms", 0, 500)
    sat_s = slider(3, "Saturation", "saturation", 1.0, 3.0)
    pf = ttk.Frame(tf)
    pf.grid(row=2, column=2, rowspan=2, padx=(8, 0))
    # Ambilight / Hue-style presets: (smoothing ms, saturation)
    for i, (name, ms, sat) in enumerate([("Movie", 180, 1.4), ("Game", 60, 1.7), ("Relax", 450, 1.2)]):
        ttk.Button(pf, text=name, width=7,
                   command=lambda ms=ms, sat=sat: (smooth_s.set(ms), sat_s.set(sat))).grid(row=0, column=i)
    slider(4, "Min glow", "min_bright", 0.0, 0.3)
    slider(9, "Brightness boost", "boost", 1.0, 3.0)  # screen + Music + Screen
    slider(5, "Beat sensitivity", "sensitivity", 1, 10)
    slider(6, "Light timing ms", "offset_ms", -150, 300)  # + = later (Bluetooth speaker lag)
    combo(7, "Palette", "palette", ["auto", "party", "warm", "cool", "neon"])
    slider(8, "Intensity", "intensity", 0.0, 1.0)  # subtle .. intense (Hue-style)
    ttk.Button(tf, text="Reset tuning", command=lambda: [r() for r in resets]).grid(row=10, column=1, sticky="e")

    def show():
        root.deiconify()
        root.lift()
        root.focus_force()

    def quit_app():
        icon.stop()
        root.quit()  # not destroy(): poll() still touches widgets after this returns
        if not (WIN and tray):
            root.destroy()

    def later(fn, *a):  # pystray callbacks run on its own thread; hop to tk thread
        return lambda *_: calls.put(lambda: fn(*a))

    def mode_item(label, value):
        return pystray.MenuItem(label, later(set_mode, value), radio=True,
                                checked=lambda _: settings["mode"] == value)

    # pystray's macOS backend needs the main thread, which Tk owns: no tray there.
    # On Linux pystray connects to X at import, so a Wayland-only/headless session means no tray.
    pystray = None
    if not MAC:
        try:
            import pystray
        except Exception:
            log.exception("no system tray")
    icon = NoTray() if pystray is None else pystray.Icon("BeamingLYT", tray_image(), "BeamingLYT", pystray.Menu(
        pystray.MenuItem("Show", later(show), default=True),
        mode_item("Effect", "manual"),
        mode_item("Music sync", "music"),
        mode_item("Screen sync", "screen"),
        mode_item("Music + Screen", "av"),
        mode_item("Colour fade", "fade"),
        pystray.MenuItem("Rainbow", later(rainbow)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Turn on", lambda *_: strip.send(pkt(POWER, 1))),
        pystray.MenuItem("Turn off", lambda *_: strip.send(pkt(POWER, 0))),
        pystray.MenuItem("Start with Windows" if WIN else "Start at login", lambda *_: set_autostart(not autostart_enabled()),
                         checked=lambda _: autostart_enabled()),
        pystray.MenuItem("Quit", later(quit_app)),
    ))
    tray = False
    if pystray:
        try:
            icon.run_detached()
            tray = True
        except Exception:
            log.exception("no system tray")
    if not tray:
        icon = NoTray()
    # Linux trays can start yet never dock (GNOME, bare X), so only Windows hides to the tray on close.
    # Elsewhere closing quits, --tray (autostart) opens minimised, and the login toggle lives in the window.
    if not (WIN and tray):
        root.protocol("WM_DELETE_WINDOW", quit_app)
        login = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(f, text="Start at login", variable=login,
                        command=lambda: set_autostart(login.get())).grid(row=8, column=0, sticky="w", pady=(8, 0))
    else:
        root.protocol("WM_DELETE_WINDOW", root.withdraw)  # close = hide to tray
    if "--tray" in sys.argv:
        root.withdraw() if WIN and tray else root.iconify()

    def poll():
        while not calls.empty():
            calls.get()()
        if settings["dirty"]:
            settings["dirty"] = False
            keep = ("level", "mode", "effect", "rgb")
            CONFIG.write_text(json.dumps({**{k: settings[k] for k in keep}, "sync": cfg}))
        text = strip.status + (f"  |  {settings['sync']}" if settings["sync"] else "")
        status.set(text)
        icon.title = f"BeamingLYT: {text}"[:127]  # Windows tooltip limit
        root.after(200, poll)

    set_mode()  # resume last mode (music/screen sync restart after reboot)
    poll()
    root.mainloop()


if __name__ == "__main__":
    main()
