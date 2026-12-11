"""Self-check for the pure parts: run `python test_app.py`."""
import numpy as np

import sys
import threading
import time

from app import BRIGHT, COLOR, EFFECTS, LENGTH, POWER, SOLID, autostart_cmd, color, pkt
from sync import DEFAULTS, MusicSync, ScreenSync, Smoother, analyze_frame, fade_loop

# --- effect names line up with uniled's ids (spot checks across every family)
assert len(EFFECTS) == 143 and EFFECTS[SOLID] == "Solid colour"
for n, name in {0x01: "Rainbow", 0x05: "Fire Red/Yellow", 0x19: "Gradual Snake Red/Green",
                0x2D: "Gradual Snake Purple/White", 0x2E: "Wave Red", 0x49: "Wave Purple/White",
                0x51: "Background Stars Red", 0x5D: "Background Stars White", 0x5E: "Breath Red",
                0x6C: "Stack Full Colour", 0x72: "Stack Purple/White", 0x78: "Snake Green/White",
                0x87: "Segment Spin Red", 0x8E: "Gradient"}.items():
    assert EFFECTS[n] == name, (hex(n), EFFECTS[n])
assert len(set(EFFECTS.values())) == len(EFFECTS)  # unique names (UI looks them up by name)
assert pkt(LENGTH, 30) == bytes.fromhex("a068011e")  # verified on strip

# --- colour fade: full colours, moving, stops on request
got = []
stop = threading.Event()
th = threading.Thread(target=fade_loop, args=(got.append, stop, dict(DEFAULTS, speed=10)))
th.start()
time.sleep(1.0)  # CI macOS runners oversleep: keep the bar low
stop.set()
th.join(1)
assert not th.is_alive() and len(got) > 5 and len(set(got)) > 3, (len(got), len(set(got)))
assert all(max(c) == 255 for c in got)

# --- protocol: bytes verified against the real strip's state replies
assert pkt(POWER, 0) == bytes.fromhex("a0620100")
assert pkt(BRIGHT, 64) == bytes.fromhex("a0660140")
assert color(255, 0, 0) == bytes.fromhex("a06904ff0000ff")
assert color(1, 2, 3, 4)[1] == COLOR
assert autostart_cmd().endswith(" --tray") and ("pythonw.exe" in autostart_cmd() or sys.platform != "win32")

# --- single instance: second launch pokes the first instead of running
import threading
import app

app.INSTANCE_PORT = 47699  # not the real app's port
poked = threading.Event()
assert app.first_instance(poked.set) is True
assert app.first_instance(lambda: None) is False
assert poked.wait(2)

# --- login autostart on Linux (.desktop) and macOS (LaunchAgent plist), written to a temp dir
import plistlib
import tempfile
from pathlib import Path

for mac in (False, True):
    app.WIN, app.MAC = False, mac
    app.LOGIN_FILE = Path(tempfile.mkdtemp()) / ("a.plist" if mac else "autostart/a.desktop")
    app.set_autostart(True)
    assert app.autostart_enabled()
    if mac:
        assert plistlib.loads(app.LOGIN_FILE.read_bytes())["ProgramArguments"][-1] == "--tray"
    else:
        assert "\nExec=" in app.LOGIN_FILE.read_text() and app.LOGIN_FILE.read_text().count("--tray") == 1
    app.set_autostart(False)
    assert not app.autostart_enabled()
app.WIN, app.MAC = sys.platform == "win32", sys.platform == "darwin"

# --- screen
red_lb = np.zeros((90, 160, 3), np.uint8)
red_lb[15:75, :, 0] = 255  # red picture inside letterbox bars
col, bright, _ = analyze_frame(red_lb)
assert col.argmax() == 0 and col[1] < 0.01 and bright > 0.95, (col, bright)  # bars cropped, full brightness

mostly_grey = np.full((90, 160, 3), 120, np.uint8)
mostly_grey[:10, :20] = (0, 60, 255)  # small blue logo on grey UI
col, _, _ = analyze_frame(mostly_grey, vibrant=True)
assert col.min() > 0.8, col  # speck (<10 % share) never wins: stays grey
col, _, _ = analyze_frame(mostly_grey, vibrant=False)
assert col.min() > 0.8, col  # average stays grey
big_blue = mostly_grey.copy()
big_blue[:, :50] = (0, 60, 255)  # ~30 % blue panel
col, _, _ = analyze_frame(big_blue)
assert col.argmax() == 2 and col[0] < 0.1, col  # sizeable colourful area beats grey

edge_vs_centre = np.full((90, 160, 3), 40, np.uint8)
edge_vs_centre[:, :24] = (255, 0, 0)  # red strip at the left edge
edge_vs_centre[30:60, 44:116] = (0, 0, 255)  # centred blue, 30 x 72 = same pixel count as red's 90 x 24
col, _, _ = analyze_frame(edge_vs_centre)
assert col.argmax() == 0, col  # edges count more: the strip sits behind them


def split(red_frac):  # red top part, blue bottom part
    f = np.zeros((90, 160, 3), np.uint8)
    n = int(90 * red_frac)
    f[:n] = (255, 0, 0)
    f[n:] = (0, 0, 255)
    return f


_, _, red = analyze_frame(split(0.6))
col, _, _ = analyze_frame(split(0.45), prev=red)
assert col.argmax() == 0, col  # hysteresis: near-equal split keeps the current colour
col, _, _ = analyze_frame(split(0.25), prev=red)
assert col.argmax() == 2, col  # clear majority still switches

dark = np.zeros((90, 160, 3), np.uint8)
dark[:, :40] = (90, 40, 0)  # dim orange 25 % on black
col, bright, _ = analyze_frame(dark)
assert col.argmax() == 0 and col[2] < 0.05 and bright < 0.6, (col, bright)  # dark scene keeps its colour

col, bright, _ = analyze_frame(np.zeros((90, 160, 3), np.uint8))  # black frame: no crash, dark
assert bright == 0

cfg = dict(DEFAULTS)
s = ScreenSync(cfg)
out = s.step(np.zeros((90, 160, 3), np.uint8), 0.0)
assert max(out) == round(cfg["min_bright"] * 255), out  # glow floor

grey = np.full((90, 160, 3), 100, np.uint8)  # mid-grey scene, perceptual brightness ~0.39
flat = ScreenSync(dict(cfg, boost=1.0)).step(grey, 0.0)
lifted = ScreenSync(dict(cfg, boost=2.0)).step(grey, 0.0)
assert abs(flat[0] - 100) <= 1 and 155 < lifted[0] < 165, (flat, lifted)  # boost 1 = as screen; 2 lifts mids
assert ScreenSync(dict(cfg, boost=3.0)).step(np.full((90, 160, 3), 255, np.uint8), 0.0) == (255, 255, 255)

sm = Smoother()
sm.update([0, 0, 0], 0.1, 0.0)
assert abs(sm.update([0.2, 0, 0], 0.1, 0.1)[0] - 0.2 * (1 - np.exp(-2)) ** 2) < 1e-9  # two stages of tau/2
sm2 = Smoother()
sm2.update([0, 0, 0], 0.1, 0.0)
sm2.update([1, 0, 0], 0.1, 0.017, cut_tau=0.03)
assert sm2.update([1, 0, 0], 0.1, 0.067, cut_tau=0.03)[0] > 0.6  # held scene cut lands fast
ease = Smoother()
ease.update([0, 0, 0], 0.06, 0)  # Game preset: eases in (no jump on the first frame), lands within ~120 ms
steps = [ease.update([1, 1, 1], 0.06, i / 94)[0] for i in range(1, 13)]
assert steps[0] < 0.1 and steps[-1] > 0.9, steps  # one stage would jump 0.16
sm3 = Smoother()
sm3.update([0, 0, 0], 0.1, 0.0)
sm3.update([1, 1, 1], 0.1, 0.017, cut_tau=0.03)  # one-frame white flash (muzzle flash)
assert sm3.update([0, 0, 0], 0.1, 0.034, cut_tau=0.03).max() < 0.2  # not snapped: strip doesn't flash

# --- music: synthetic drum kit (kick 1+3, snare 2+4, hats 8ths) over noise
SR, HOP = 48000, 512
rng = np.random.default_rng(0)


def kit(seconds, volume=1.0, bpm=120, mute=None):
    """Returns (audio, drum-hit times). mute=(t0, t1): drums out, quiet pad only (breakdown)."""
    t = np.arange(int(seconds * SR)) / SR
    x = 0.01 * rng.standard_normal(len(t))
    beat, hits = 60 / bpm, []

    def add(start, dur, f):
        k = (t >= start) & (t < start + dur)
        x[k] += f(t[k] - start)

    for j, s in enumerate(np.arange(0.1, seconds - 0.3, beat)):
        if mute and mute[0] <= s < mute[1]:
            continue
        hits.append(s)
        if j % 2 == 0:  # kick
            add(s, 0.15, lambda u: np.sin(2 * np.pi * (50 + 60 * np.exp(-u * 30)) * u) * np.exp(-u * 25))
        else:  # snare: 220 Hz body + noise
            add(s, 0.15, lambda u: (0.6 * np.sin(2 * np.pi * 220 * u) + 0.3 * rng.standard_normal(len(u))) * np.exp(-u * 30))
        for h in (s, s + beat / 2):  # closed hats: 2nd difference of noise = mostly > 6 kHz
            add(h, 0.04, lambda u: 0.4 * np.diff(rng.standard_normal(len(u) + 2), 2) * np.exp(-u * 150))
    if mute:
        add(mute[0], mute[1] - mute[0], lambda u: 0.1 * np.sin(2 * np.pi * 220 * u) + 0.08 * np.sin(2 * np.pi * 330 * u))
    return x * volume, np.array(hits)


def run(x, style="auto", **cfg):
    m = MusicSync(dict(DEFAULTS, music_style=style, **cfg))
    outs, beats = [], []
    for i in range(0, len(x) - HOP, HOP):
        n = m.beats
        outs.append(m.step(x[i:i + HOP], (i + HOP) / SR))  # now = time of newest sample
        if m.beats > n:
            beats.append((i + HOP) / SR)
    return m, outs, np.array(beats)


def timing(beats, hits, since):
    """Signed error of each beat after `since` against the nearest drum hit."""
    b = beats[(beats > since) & (beats < hits.max() + 0.1)]  # after the song ends prediction runs on
    return np.array([x - hits[np.abs(hits - x).argmin()] for x in b])


for bpm, vol in ((120, 1.0), (120, 0.05), (90, 1.0), (128, 1.0), (150, 1.0)):  # AGC: -26 dB works too
    x, hits = kit(12, vol, bpm)
    m, outs, beats = run(x)
    assert abs(m.tempo.bpm() / bpm - 1) < 0.03, (bpm, vol, m.tempo.bpm())
    err = timing(beats, hits, 6)
    assert len(err) >= round(5.5 * bpm / 60) - 1 and np.abs(err).max() < 0.035, (bpm, vol, len(err), err.round(3))
    assert max(max(o) for o in outs) > 200  # beats flash bright

x, hits = kit(12, bpm=120)  # negative offset: beats fire early to cancel output latency
_, _, beats = run(x, offset_ms=-60)
err = timing(beats, hits, 6)
assert -0.085 < err.mean() < -0.035, err.round(3)

x, hits = kit(16, bpm=124, mute=(6, 10))  # breakdown then drums return = exactly one drop
m, _, _ = run(x)
assert m.drops == 1, m.drops

m, outs, beats = run(np.zeros(SR * 2))  # silence: no beats, only the glow floor
assert len(beats) == 0 and max(max(o) for o in outs) <= round(DEFAULTS["min_bright"] * 255) + 1

x, _ = kit(10, bpm=120)  # intensity: intense = deeper contrast than subtle
contrast = lambda o: np.ptp([max(v) for v in o[len(o) // 2:]])
assert contrast(run(x, intensity=1.0)[1]) > contrast(run(x, intensity=0.0)[1]) + 40
m, outs, _ = run(x, palette="cool")  # fixed palette: hue stays in the cool set
import colorsys as _cs
hs = [_cs.rgb_to_hsv(*(np.array(o) / 255))[0] for o in outs[len(outs) // 2:] if max(o) > 60]
assert all(0.45 <= h <= 0.83 for h in hs), (min(hs), max(hs))

assert [m._flash_ok(100.0) for _ in range(5)] == [True] * 3 + [False] * 2  # max 3 flashes per second

t = np.arange(SR * 2) / SR
m, outs, _ = run(0.5 * np.sin(2 * np.pi * 80 * t), "spectrum")  # pure bass -> red
r, g, b = outs[-1]
assert r > 150 and g < r / 3 and b < r / 3, outs[-1]

# visualizer: hue follows the notes (A vs D#: opposite on the circle of fifths), brightness follows every hit
t5 = np.arange(SR * 5) / SR  # no hits: colour drifts to the chord over 1.5 s
hue = lambda f: _cs.rgb_to_hsv(*(np.array(run(0.3 * np.sin(2 * np.pi * f * t5), "visualizer")[1][-1]) / 255))[0]
assert abs((hue(220) - hue(311.1) + 0.5) % 1 - 0.5) > 0.4, (hue(220), hue(311.1))
assert abs((hue(220) - hue(330) + 0.5) % 1 - 0.5) < 0.15  # fifth apart = neighbouring colours
# within a song, a chord change (A -> E, a fifth) shows as a clear colour change: spread x3 around the key
t8, t3 = np.arange(SR * 8) / SR, np.arange(SR * 3) / SR
outs = run(0.3 * np.r_[np.sin(2 * np.pi * 220 * t8), np.sin(2 * np.pi * 330 * t3)], "visualizer")[1]
h1, h2 = (_cs.rgb_to_hsv(*(np.array(outs[i]) / 255))[0] for i in (len(t8) // HOP - 1, -1))
assert abs((h1 - h2 + 0.5) % 1 - 0.5) > 0.18, (h1, h2)
x, _ = kit(6, bpm=120)
v = [max(o) for o in run(x, "visualizer")[1][len(x) // HOP // 2:]]
assert np.ptp(v) > 120, np.ptp(v)
rng = np.random.default_rng(3)  # piano, no drums: still pops on its own note attacks (threshold adapts per song)
x = np.zeros(SR * 12)
for k, at in enumerate(np.cumsum(rng.choice([0.25, 0.5, 0.75], 30))):
    u = np.arange(SR) / SR
    note = np.exp(-u / 0.5) * sum(np.sin(2 * np.pi * 220 * 2 ** (k * 5 % 15 / 12) * j * u) / j for j in range(1, 6))
    i0 = int(at * SR)
    x[i0:i0 + SR] += (rng.uniform(0.1, 0.3) * note)[:len(x[i0:i0 + SR])]
m = MusicSync(dict(DEFAULTS, music_style="visualizer"))
pops = 0
for i in range(0, len(x) - HOP, HOP):
    t0 = m.vhit
    m.step(x[i:i + HOP], (i + HOP) / SR)
    pops += m.vhit != t0 and i > 4 * SR
assert 1.0 < pops / 8 <= 3.0, pops / 8
assert max(max(o) for o in run(np.zeros(SR * 2), "visualizer")[1]) <= round(DEFAULTS["min_bright"] * 255) + 1

# music + screen: screen hue, beat brightness; silent black screen still glows
from sync import av_mix, follow
e = 0.0
rise = [e := follow(e, 1.0, 1 / 94) for _ in range(15)]  # gunshot: swells over ~150 ms, not one frame
assert rise[0] < 0.2 and rise[-1] > 0.85, rise
assert follow(1.0, 0.0, 1 / 94) > 0.95  # falls back slowly
assert av_mix((0, 0, 255), 1.0, 0.05, 0.7) == (0, 0, 255)  # bright scene + beat = full
assert av_mix((0, 0, 255), 0.0, 0.05, 1.0) == (0, 0, 13)  # silence at full intensity: down to the floor
assert av_mix((0, 0, 13), 1.0, 0.05, 0.7) == (0, 0, 76)  # dark scene: beats still show, but only 0.3
assert av_mix((40, 20, 0), 0.0, 0.1, 0.7) == (26, 13, 0)  # colour kept at the floor
assert av_mix((0, 0, 0), 0.0, 0.1, 0.7) == (26, 26, 26)
dim, loud = av_mix((128, 0, 0), 1.0, 0.05, 0.7), av_mix((255, 0, 0), 1.0, 0.05, 0.7)
assert dim[0] < loud[0] * 0.6, (dim, loud)  # screen brightness still matters on loud audio

# screen capture survives a fullscreen game's mode switch: dxcam hands back the same dead camera
# from create() unless it was released, so grab() must release it and make a new one
import types
import sync


class Cam:
    def __init__(self, dead):
        self.dead, self.is_released, self.frames = dead, False, []

    def grab(self):
        if self.dead or self.is_released:
            raise RuntimeError("access lost")
        return np.full((24, 24, 4), self.frames.pop(0) if self.frames else 0, np.uint8)

    def release(self):
        self.is_released = True


cams = [Cam(dead=True)]
def create(output_color):
    if cams[-1].is_released:
        cams.append(Cam(dead=False))
    return cams[-1]


real = sys.modules.get("dxcam")
sys.modules["dxcam"] = types.SimpleNamespace(create=create)
try:
    grab = sync.make_grabber()
    assert grab() is None  # dead camera: released and replaced
    assert len(cams) == 2 and grab().shape == (2, 2, 3)
    # fullscreen game: live frames 1, 2, 3... interleaved with a frozen old frame 9
    cams[-1].frames = [9, 1, 9, 2, 9, 9, 3, 4, 9, 5]
    got = [None if (g := grab()) is None else int(g[0, 0, 0]) for _ in range(10)]
    assert got == [9, 1, None, 2, None, None, 3, 4, None, 5], got  # only its first sighting gets through
finally:
    sys.modules.pop("dxcam")
    if real is not None:
        sys.modules["dxcam"] = real

print("ok")
