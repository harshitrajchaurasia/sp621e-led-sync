"""Screen + music analysis for a single-colour strip.

The analyzers are pure numpy (testable); the capture loops at the bottom feed them.
Techniques follow Hyperion/HyperHDR (screen) and audio-reactive-led-strip / LedFx / WLED-SR (music):
linear-light colour maths, letterbox removal, dominant-hue extraction, time-based smoothing that snaps
on scene cuts, per-band auto-gain, rise/decay filters, spectral-flux beat detection with adaptive threshold.
"""
import colorsys
import contextlib
import logging
import math
import sys
import time
from collections import deque

import numpy as np

DEFAULTS = {
    "screen_style": "vibrant",  # vibrant = dominant colour, average = plain mean
    "music_style": "visualizer",  # visualizer | auto | spectrum | energy
    "smooth_ms": 120,  # screen smoothing time constant
    "saturation": 3.0,  # 1 = as on screen, higher = punchier (3 = max: tested best on a real strip)
    "boost": 3.0,  # screen brightness lift: 1 = follow screen, 3 = mids near full (tested best on a real strip)
    "min_bright": 0.05,  # floor so dark scenes / quiet music still glow
    "sensitivity": 5,  # beat sensitivity 1..10
    "intensity": 0.7,  # 0 subtle (slow colour shifts, soft pulses) .. 1 intense (deep pulses, flashes)
    "palette": "auto",  # auto (by song energy) | party | warm | cool | neon
    "offset_ms": 0,  # light timing: >0 later (speaker lag), <0 beats fire earlier
    "speed": 2,  # built-in effect speed 1..10; also Colour fade pace
    "length": 30,  # built-in effect pattern length 1..150
    "white_balance": [1.0, 1.0, 1.0],  # ponytail: calibration knob, JSON only; tune if whites look blue/green
}

# sRGB -> linear light lookup for 8-bit input
LUT = np.where((v := np.arange(256) / 255) <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


def to8(rgb, wb=(1, 1, 1)):
    return tuple(int(round(min(max(c * w, 0.0), 1.0) * 255)) for c, w in zip(rgb, wb))


class Smoother:
    """Time-based smoothing (frame-rate independent): two exponential stages of tau/2 each, so a change
    eases in (no first-frame jump) and still lands fast (90 % in ~1.9 tau vs 2.3 tau for one stage).
    A large jump that persists for `cut_hold` s = scene cut: tau drops to cut_tau (Hue resets its filter
    on cuts). Shorter jumps (muzzle flash, lightning, strobes) just get normal smoothing."""

    def __init__(self):
        self.value = None
        self.mid = None  # first stage
        self.t = None
        self.jump = None  # time the current large jump started

    def update(self, target, tau, now, cut_tau=None, cut_dist=0.3, cut_hold=0.04):
        target = np.asarray(target, float)
        if self.value is None:
            self.value, self.mid, self.t = target, target, now
            return self.value
        dt, self.t = max(now - self.t, 0.0), now
        if cut_tau is not None and np.abs(target - self.value).max() > cut_dist:
            self.jump = now if self.jump is None else self.jump
            if now - self.jump >= cut_hold:
                tau = min(tau, cut_tau)
        else:
            self.jump = None
        a = 1.0 - math.exp(-2 * dt / tau) if tau > 0 else 1.0
        self.mid = self.mid + (target - self.mid) * a
        self.value = self.value + (self.mid - self.value) * a
        return self.value


# ---------------------------------------------------------------- screen


def crop_bars(lin, thresh=0.003):
    """Drop near-black rows/cols at the edges (letterbox / pillarbox). Keeps all if the scene is just dark."""
    rows = np.flatnonzero(lin.mean(axis=(1, 2)) > thresh)
    cols = np.flatnonzero(lin.mean(axis=(0, 2)) > thresh)
    if len(rows) < lin.shape[0] * 0.2 or len(cols) < lin.shape[1] * 0.2:
        return lin
    return lin[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def edge_weights(h, w):
    """The strip sits behind the screen edges, so edge pixels count more (Ambilight/Ambit sample edges)."""
    y = np.abs(np.linspace(-1, 1, h))[:, None]
    x = np.abs(np.linspace(-1, 1, w))[None, :]
    return (0.25 + 0.75 * np.maximum(x, y)).ravel()


def kmeans(p, w, k=4, iters=6):
    """Weighted k-means with deterministic farthest-point seeds. Returns (centres, weighted shares)."""
    c = [np.average(p, axis=0, weights=w)]
    d = ((p - c[0]) ** 2).sum(1)
    for _ in range(k - 1):
        c.append(p[d.argmax()])
        d = np.minimum(d, ((p - c[-1]) ** 2).sum(1))
    c = np.array(c)
    for _ in range(iters):
        lab = ((c * c).sum(1) - 2 * p @ c.T).argmin(1)  # |p-c|^2 minus the constant |p|^2
        tot = np.bincount(lab, w, k)
        sums = np.stack([np.bincount(lab, w * p[:, i], k) for i in range(3)], 1)
        live = tot > 0
        c[live] = sums[live] / tot[live, None]
    return c, tot / tot.sum()


def pick_cluster(cents, shares, prev):
    """Ambit-style scoring (see docs/screen-sync-research.md):
    big share wins; bright + saturated clusters get a bonus only if they cover > 10 % (no UI specks);
    plus a continuity bonus for the colour shown last (stops flip-flop between two near-equal clusters)."""
    best, top = cents[0], -1.0
    for c, s in zip(cents, shares):
        v = c.max()
        sat = (v - c.min()) / v if v > 0 else 0.0
        score = 2 * s ** 0.6
        if v > 0.1 and sat > 0.15 and s > 0.10:
            score += sat + 1.3 * v ** 1.5
        if prev is not None:
            score += 0.5 * max(0.0, 1 - np.linalg.norm(c - prev) / math.sqrt(3))
        if score > top:
            best, top = c, score
    return best


def analyze_frame(rgb8, vibrant=True, prev=None):
    """RGB uint8 frame -> (colour with max channel = 1, perceptual brightness 0..1, picked cluster).
    vibrant: 4-cluster k-means in gamma space (sqrt of linear ~ perceptual), scored by pick_cluster.
    prev = cluster returned last frame (hysteresis)."""
    lin = crop_bars(LUT[rgb8])
    px = lin.reshape(-1, 3)
    w = edge_weights(*lin.shape[:2])
    bright = float(np.average(px.max(1), weights=w)) ** (1 / 2.2)
    pick = None
    if vibrant:
        cents, shares = kmeans(np.sqrt(px[::2]), w[::2])  # half the pixels: same shares, half the CPU
        pick = pick_cluster(cents, shares, prev)
        col = pick ** 2
    else:
        col = np.average(px, axis=0, weights=w)
    if col.max() < 1e-6:  # pure black: neutral, so the glow floor still shows
        return np.ones(3), bright, pick
    return col / col.max(), bright, pick


class ScreenSync:
    def __init__(self, cfg):
        self.cfg = cfg
        self.smooth = Smoother()
        self.last = None
        self.pick = None

    def step(self, rgb8, now):
        """rgb8 = new downsampled frame, or None (no new frame: keep smoothing toward last target)."""
        c = self.cfg
        if rgb8 is not None:
            col, bright, self.pick = analyze_frame(rgb8, c["screen_style"] == "vibrant", self.pick)
            bright = 1 - (1 - bright) ** c["boost"]  # lift mids, 0 and 1 stay put (no clipping)
            self.last = col ** c["saturation"] * max(bright, c["min_bright"])
        if self.last is None:
            return 0, 0, 0
        out = self.smooth.update(self.last, c["smooth_ms"] / 1000, now, cut_tau=0.08)  # cuts land in ~150 ms: fast, not a hard switch
        return to8(out, c["white_balance"])


# ---------------------------------------------------------------- music


class Onset:
    """Percussive onset in one frequency range: positive jump in log band energy (energy flux; robust for
    drums, volume independent) above an adaptive threshold mean + k*std of recent flux, never below
    `floor` (natural log units: 0.7 ~ 3 dB). Lockout stops one hit firing twice."""

    def __init__(self, freqs, lo, hi, lockout, floor=0.7):
        self.band = (freqs >= lo) & (freqs < hi)
        self.lockout, self.floor = lockout, floor
        self.prev = None
        self.peak = 1e-12
        self.hist = deque(maxlen=140)  # ~1.5 s at 512-sample hops
        self.last = -1.0
        self.count = 0

    def step(self, mag, now, k, active):
        energy = float(np.sum(mag[self.band] ** 2))
        self.peak = max(energy, self.peak * 0.999)  # ~10 s memory at 94 hops/s
        active = active and energy > 0.03 * self.peak  # a hit must be within 15 dB of recent hits
        loge = math.log(energy + 1e-12)
        flux = 0.0 if self.prev is None else max(loge - self.prev, 0.0)
        self.prev = loge
        h = np.array(self.hist) if self.hist else np.zeros(1)
        thresh = max(h.mean() + k * h.std(), self.floor)
        self.hist.append(flux)
        warm = len(self.hist) > 20  # skip the first ~0.2 s: empty buffer filling looks like a jump
        hit = warm and active and flux > thresh and now - self.last > self.lockout
        if hit:
            self.last = now
            self.count += 1
        return hit


class Tempo:
    """Causal beat tracker in the BTrack / Davies-Plumbley family.
    Onset-strength history (6 s) -> autocorrelation (+ 2x-lag comb) x log-Gaussian tempo prior around
    120 BPM -> period; comb over the last 4 beats -> phase; predicted beats fire on schedule, so the pulse
    stays steady through fills and can fire early (`lead` frames) to cancel output latency.
    Everything in frames (one frame = one audio hop)."""

    def __init__(self, fr):
        self.fr = fr
        self.odf = deque(maxlen=int(6 * fr))
        self.lags = np.arange(int(fr * 60 / 190), int(fr * 60 / 60) + 1)  # 190..60 BPM
        bpm = 60 * fr / self.lags
        self.prior = np.exp(-0.5 * (np.log2(bpm / 120) / 0.8) ** 2)
        self.period = None  # frames per beat
        self.cand = None  # tempo change must be seen twice in a row
        self.next = None  # frame of next predicted beat
        self.n = 0
        self.conf = 0.0  # periodicity strength 0..1 (normalised autocorrelation peak)
        self.count = 0

    def bpm(self):
        return 60 * self.fr / self.period if self.period else 0.0

    def phase(self):
        """Fraction of the beat elapsed since the last beat, 0..1 (0 before lock)."""
        return 0.0 if self.next is None else ((self.n - self.next) / self.period) % 1

    def _estimate(self):
        # smooth 1-frame onset spikes so non-integer periods (150 BPM = 37.5 frames) still correlate
        x = np.convolve(np.asarray(self.odf, float), [0.1, 0.2, 0.4, 0.2, 0.1], "same")
        x = x - x.mean()
        e = x @ x + 1e-12
        if e < 1e-6:  # silence: nothing to track, keep the last tempo
            return
        ac = lambda l: (x[l:] @ x[:-l]) / e * len(x) / (len(x) - l)
        a1 = np.array([ac(l) for l in self.lags])
        a2 = np.array([ac(2 * l) if 2 * l < len(x) - 50 else 0.0 for l in self.lags])
        score = (a1 + 0.5 * np.maximum(a2, 0)) * self.prior
        i = int(score.argmax())
        self.conf = 0.8 * self.conf + 0.2 * max(float(a1[i]), 0.0)
        if 0 < i < len(score) - 1:  # parabolic refinement: sub-frame period
            y0, y1, y2 = score[i - 1:i + 2]
            d = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2 + 1e-12)
            p = self.lags[i] + max(-0.5, min(0.5, d))
        else:
            p = float(self.lags[i])
        if self.period is None or abs(p / self.period - 1) < 0.06:
            self.period = p if self.period is None else 0.8 * self.period + 0.2 * p
            self.cand = None
        elif self.cand is not None and abs(p / self.cand - 1) < 0.06:
            self.period, self.cand = p, None  # confirmed tempo change
        else:
            self.cand = p
        # phase: which offset (frames since last beat) best fits a comb of 4 beats into recent onsets
        P = self.period
        ph = np.arange(int(P))
        score = sum(w * x[np.clip(len(x) - 1 - ph - int(round(j * P)), 0, None)] for j, w in enumerate((1, .8, .6, .4)))
        last = self.n - int(ph[int(score.argmax())])  # frame of most recent beat
        pred = last + P
        if self.next is None:
            self.next = pred
        else:
            err = (pred - self.next + P / 2) % P - P / 2  # wrap: compare against the nearest beat
            self.next += err if abs(err) > 0.25 * P else 0.5 * err

    def step(self, onset, lead=0):
        """Feed one frame of onset strength. Returns True on a (predicted) beat."""
        self.odf.append(onset)
        self.n += 1
        if len(self.odf) >= 3 * self.fr and self.n % 12 == 0:  # re-estimate every ~0.13 s
            self._estimate()
        if self.next is not None and self.n + lead >= self.next:
            self.next += self.period * math.ceil((self.n + lead - self.next + 1e-9) / self.period)
            self.count += 1
            return True
        return False


# palettes by arousal (Whiteford 2018 / Isbilen: calm -> blue, energetic -> warm, saturated)
PALETTES = ((0.60, 0.68, 0.76, 0.52),  # calm: blues, violet, teal
            (0.50, 0.83, 0.58, 0.92),  # groove: teal, magenta, azure, pink
            (0.00, 0.08, 0.94, 0.13, 0.88))  # hype: red, orange, rose, amber, magenta
# fixed palettes (Hue / Nanoleaf style user choice); "auto" = pick by energy from PALETTES
FIXED_PALETTES = {"party": (0.00, 0.33, 0.66, 0.83, 0.13, 0.50),
                  "warm": (0.00, 0.05, 0.10, 0.95, 0.90),
                  "cool": (0.50, 0.55, 0.62, 0.70, 0.78),
                  "neon": (0.83, 0.50, 0.92, 0.30, 0.58)}


class MusicSync:
    """Audio hops -> colour.
    auto:     beat-tracked pulse, colour steps on bars (faster when energetic), palette from energy,
              white accents on off-beat hits, breakdown breathing, drop flash when the kick returns
    visualizer: hue from the notes playing (chroma on the circle of fifths), brightness from loudness + every onset
    spectrum: bass/mid/treble drive red/green/blue
    energy:   loudness drives brightness, spectral brightness (centroid) drives hue warm->cool
    """

    SQUELCH = 10 ** (-55 / 20)  # rms below this = silence
    MAX_FLASHES = 3  # per second: photosensitivity guideline

    def __init__(self, cfg, sr=48000, n_fft=2048, hop=512):
        self.cfg, self.sr = cfg, sr
        self.fr = sr / hop
        self.buf = np.zeros(n_fft)
        self.win = np.hanning(n_fft)
        f = np.fft.rfftfreq(n_fft, 1 / sr)
        self.freqs = f
        self.bands = [(f >= 20) & (f < 250), (f >= 250) & (f < 2000), (f >= 2000) & (f < 12000)]
        # 24 log-spaced bands 40 Hz..16 kHz for the onset-strength function (SuperFlux-style)
        idx = np.searchsorted(f, np.geomspace(40, 16000, 25))
        for i in range(1, len(idx)):
            idx[i] = max(idx[i], idx[i - 1] + 1)
        self.edges = idx
        self.low = np.geomspace(40, 16000, 25)[1:] <= 160  # kick-range log bands
        # visualizer: own 8192 window (5.9 Hz bins: a semitone apart from ~120 Hz up), each 130 Hz..4 kHz bin's
        # pitch class placed on the circle of fifths (related keys = near hues)
        self.cbuf, self.cwin = np.zeros(8192), np.hanning(8192)
        cf = np.fft.rfftfreq(8192, 1 / sr)
        sel = (cf > 130) & (cf < 4000)
        ang = 2 * np.pi * ((np.round(12 * np.log2(cf[sel] / 440)).astype(int) * 7) % 12) / 12
        self.chroma = sel, np.cos(ang), np.sin(ang)
        self.hx = self.hy = self.kx = self.ky = 0.0  # chord / song key (chroma vectors)
        self.blong, self.batt = np.full(3, 1e-6), np.zeros(3)  # per-band long average / fast follower (MilkDrop)
        self.gpeak = self.gfall = 0.0  # cava gravity fall-off
        self.flux_avg, self.spark, self.vhue, self.vhit = 1e-3, 0.0, 0.0, -1.0
        self.pthr = 2.0  # pop threshold (onset strength / its 1 s average), adapts per song
        self.prev_log = None
        self.kick = Onset(f, 40, 160, 0.2)
        self.accent = Onset(f, 180, 16000, 0.12)  # snare / clap / hat / stabs
        self.tempo = Tempo(self.fr)
        self.gain = np.full(3, 1e-6)
        self.energy = np.zeros(3)
        self.loud = 0.0
        self.long, self.peak = 0.0, 1e-6  # slow loudness and its 30 s peak -> relative energy
        self.density = 0.0  # onsets per second
        self.arousal = 0.5
        self.tier = 1
        self.pos_kick = np.zeros(4)  # kick strength per beat-in-bar -> downbeat
        self.pulse = self.white = 0.0
        self.bass_slow = 0.0
        self.hue = self.target = PALETTES[1][0]
        self.pal_i = 0
        self.flashes = deque()
        self.last_kick = -10.0
        self.out = deque()  # (time, rgb) delay line for positive offset
        self.drops = 0
        self.level = 0.0
        self.t = None

    @property
    def beats(self):
        return self.tempo.count

    def _flash_ok(self, now):
        while self.flashes and now - self.flashes[0] > 1.0:
            self.flashes.popleft()
        if len(self.flashes) < self.MAX_FLASHES:
            self.flashes.append(now)
            return True
        return False

    def step(self, hop, now):
        """hop: mono float samples (typically 512). Returns rgb8."""
        c = self.cfg
        dt = 0.0 if self.t is None else now - self.t
        self.t = now
        n = len(hop)
        self.buf = np.roll(self.buf, -n)
        self.buf[-n:] = hop
        mag = np.abs(np.fft.rfft(self.buf * self.win))
        pw = mag ** 2
        rms = float(np.sqrt(np.mean(self.buf[-1024:] ** 2)))
        on = rms > self.SQUELCH

        # per-band energy with peak-following auto-gain (~8 s memory) and rise/decay filtering
        e = np.array([np.sqrt(np.mean(pw[m])) for m in self.bands])
        self.gain = np.maximum(e, self.gain * math.exp(-dt / 8))
        en = np.clip(e / (self.gain + 1e-9), 0, 1) if on else np.zeros(3)
        rise, fall = 1 - math.exp(-dt / 0.02), 1 - math.exp(-dt / 0.15)
        self.energy += (en - self.energy) * np.where(en > self.energy, rise, fall)
        loud = float(en @ [0.5, 0.3, 0.2])
        self.loud += (loud - self.loud) * (rise if loud > self.loud else fall)

        # onset strength: positive log-band flux vs max-filtered previous frame (SuperFlux), kick bands x2
        sums = np.add.reduceat(pw[:self.edges[-1]], self.edges[:-1]) / np.diff(self.edges)
        logb = np.log(sums + 1e-10)
        if self.prev_log is None:
            self.prev_log = logb
        mx = np.maximum(self.prev_log, np.maximum(np.r_[self.prev_log[1:], -np.inf], np.r_[-np.inf, self.prev_log[:-1]]))
        flux = np.maximum(logb - mx, 0)
        self.prev_log = logb
        strength = float(flux.mean()) if on else 0.0

        k = 3.0 - 0.2 * c["sensitivity"]  # sensitivity 1..10 -> threshold factor 2.8..1.0
        kick = self.kick.step(mag, now, k, on)
        acc = self.accent.step(mag, now, k, on)
        self.density += ((kick + acc) * self.fr - self.density) * (1 - math.exp(-dt / 4))

        # arousal = relative loudness + onset density + tempo (all slow), palette tier with hysteresis
        self.long += (rms - self.long) * (1 - math.exp(-dt / 3))
        self.peak = max(self.long, self.peak * math.exp(-dt / 30))
        bpm = self.tempo.bpm()
        a = 0.4 * self.long / self.peak + 0.3 * min(self.density / 6, 1) + 0.3 * min(max((bpm - 80) / 70, 0), 1)
        self.arousal += (a - self.arousal) * (1 - math.exp(-dt / 2))

        offset = c.get("offset_ms", 0) / 1000  # >0: lights later (Bluetooth speakers), <0: beats earlier
        beat = self.tempo.step(strength, lead=max(0.0, -offset) * self.fr)
        P = (self.tempo.period or self.fr / 2) / self.fr  # beat period, seconds
        rhythmic = self.tempo.conf > 0.15 and on
        breakdown = now - self.last_kick > max(2.0, 4 * P)
        # intensity 0..1 = Hue "subtle .. intense": pulse depth, colour-change rate, white flashes, glide speed
        i = c.get("intensity", 0.7)
        fixed = FIXED_PALETTES.get(c.get("palette", "auto"))
        palette = lambda tier: fixed or PALETTES[tier]
        # bass transient (KeyboardVisualizer / LedFx Magnitude): reacts to every kick even before tempo lock
        self.bass_slow += (self.energy[0] - self.bass_slow) * (1 - math.exp(-dt / 1.0))
        bass_hit = min(max((self.energy[0] - self.bass_slow) * 2.5, 0.0), 1.0)
        # decay first, so a flash triggered below shows at full strength this frame
        self.pulse *= math.exp(-dt / max(0.08, 0.3 * P))  # dips well before the next beat
        self.white *= math.exp(-dt / (0.25 if self.drops and self.white > 0.6 else 0.1))
        p0 = self.pulse  # visualizer: pulse rising this hop = pop
        if kick:
            if breakdown and self.last_kick > 0 and i >= 0.3 and self._flash_ok(now):  # kick back = drop
                self.drops += 1
                self.white = 1.0
                self.pal_i += 1
                self.target = palette(2)[self.pal_i % len(palette(2))]
            self.last_kick = now
            # which beat-in-bar the kick landed on (downbeat = most kicks)
            self.pos_kick *= 0.97
            self.pos_kick[int(round(self.tempo.count + self.tempo.phase())) % 4] += 1

        if beat and rhythmic and not breakdown:
            if self._flash_ok(now):
                self.pulse = 0.75 + 0.25 * i
            b = (self.tempo.count - int(self.pos_kick.argmax())) % 4  # 0 = downbeat
            if b == 0:
                t = 0 if self.arousal < 0.35 else 2 if self.arousal > 0.65 else 1
                if t != self.tier and abs(self.arousal - 0.5) > 0.1:  # hysteresis, switch on downbeats only
                    self.tier = t
            # beats per colour step: calm 2 bars, groove 1 bar, hype 2 beats; subtle x2, intense /2
            every = max(1, int((8, 4, 2)[self.tier] * (2 if i < 0.34 else 1 if i < 0.67 else 0.5)))
            if (self.tempo.count - int(self.pos_kick.argmax())) % every == 0:  # aligned to downbeats
                pal = palette(self.tier)
                self.pal_i += 1
                self.target = pal[self.pal_i % len(pal)]
        elif acc and rhythmic and i >= 0.5:  # off-beat hit (snare/clap): short white accent
            if 0.25 < self.tempo.phase() < 0.75 and self._flash_ok(now):
                self.white = max(self.white, 0.6)

        d =(self.target - self.hue + 0.5) % 1 - 0.5  # glide the short way round the wheel
        self.hue = (self.hue + d * (1 - math.exp(-dt / (0.06 + 0.6 * (1 - i))))) % 1  # subtle = slow shifts

        style = c["music_style"]
        if style == "spectrum":
            rgb = np.clip(self.energy ** 1.5 * (0.7 + 0.3 * self.pulse) * 1.2, 0, 1)
            self.level = float(rgb.max())
        elif style == "visualizer":  # reacts to everything: notes/chords -> hue, loudness + every hit -> brightness
            # MilkDrop: each band vs its own ~4 s average (1 = usual level), so vocals and hats count like the kick
            if on:
                self.blong += (e - self.blong) * (1 - math.exp(-dt / 4))
            rel = e / self.blong if on else np.zeros(3)
            self.batt += (rel - self.batt) * np.where(rel > self.batt, 1 - math.exp(-dt / 0.02), 1 - math.exp(-dt / 0.05))
            drive = float(np.clip((self.batt - 0.7) / 1.3, 0, 1) @ [0.45, 0.35, 0.2])
            # cava gravity: hold the peak, then fall faster and faster (natural drop, no flicker)
            self.gfall += 0.028 * dt * 66
            g = max(drive, self.gpeak * (1 - self.gfall ** 2 * 2.6))
            if g <= drive:
                self.gpeak, self.gfall = drive, 0.0
            self.flux_avg += (strength - self.flux_avg) * (1 - math.exp(-dt))
            hit = min(max(strength / (3 * self.flux_avg + 1e-6) - 0.3, 0.0), 1.0)  # any band: kick, snare, hat, vocal onset
            self.spark = max(hit, self.spark * math.exp(-dt / 0.08))
            self.cbuf = np.roll(self.cbuf, -n)
            self.cbuf[-n:] = hop
            sel, cs, sn = self.chroma
            w = np.abs(np.fft.rfft(self.cbuf * self.cwin))[sel] ** 2
            a = 1 - math.exp(-dt / 0.25)  # chord colour (0.25 s average: chords, not single notes)
            self.hx += ((w @ cs) / (w.sum() + 1e-12) - self.hx) * a
            self.hy += ((w @ sn) / (w.sum() + 1e-12) - self.hy) * a
            # a song stays in one key, so raw chroma hue stayed in one colour family (heard as "just a gradient").
            # Key = 20 s chroma average; each chord is placed relative to it, spread x3: I / IV / V chords sit
            # 90 deg apart instead of 30, so every chord change is a clear colour change
            ak = 1 - math.exp(-dt / 20)
            self.kx += (self.hx - self.kx) * ak
            self.ky += (self.hy - self.ky) * ak
            key = math.atan2(self.ky, self.kx) / (2 * math.pi)
            chord = (math.atan2(self.hy, self.hx) / (2 * math.pi) - key + 0.5) % 1 - 0.5
            tgt = (key + min(0.5, max(-0.5, 3 * chord))) % 1
            # pop: a hit (kick, or strong snare/clap) flashes full and snaps to the chord colour;
            # between hits the colour holds (drifts over 1.5 s) and brightness breathes with the bands
            # every song pops on ITS strongest moments (kicks, piano attacks, vocal syllables, guitar hits):
            # threshold rises 15 % per pop and sinks over 3.5 s otherwise -> settles near 2 pops/s,
            # cava-autosens style; floor 3x average plus beat-tracker pops catch buried drums
            r = strength / max(self.flux_avg, 0.05)  # floor: no pops from tiny wobbles in attack-free music
            self.pthr = max(3.0, self.pthr * math.exp(-dt / 3.5))
            if on and r > self.pthr and now - self.vhit > 0.15 and self._flash_ok(now):
                self.pulse = 1.0
                self.pthr *= 1.15
            if self.pulse > p0 + 0.2:  # hit or tracked beat
                self.vhit = now
            d = (tgt - self.vhue + 0.5) % 1 - 0.5
            self.vhue = (self.vhue + d * (1 - math.exp(-dt / (0.03 if now - self.vhit < 0.1 else 1.5)))) % 1
            self.hue = self.vhue
            base = 0.1 * on + 0.7 * g + (0.1 + 0.2 * i) * self.spark
            v = min(1.0, max(base, (0.6 + 0.4 * i) * self.pulse))
            self.level = v
            rgb = np.array(colorsys.hsv_to_rgb(self.hue, 1, v * v))  # v**2: perceived brightness, beats stand out
        elif style == "energy":
            cen = float((mag * self.freqs).sum() / (mag.sum() + 1e-9))
            target = np.clip(math.log2(max(cen, 100) / 100) / 6, 0, 1) * 0.75  # 100 Hz red .. 6.4 kHz blue
            self.hue += (target - self.hue) * (1 - math.exp(-dt / 0.5))
            self.level = self.loud
            rgb = np.array(colorsys.hsv_to_rgb(self.hue % 1, 1, self.loud ** 2))
        else:  # auto
            if breakdown or not rhythmic:  # no beat to lock to: breathe with loudness, drift slowly
                if fixed:
                    self.target = fixed[int(now / 8) % len(fixed)]  # new palette colour every 8 s
                else:
                    self.target = (self.target + 0.02 * dt) % 1
                glow = 0.2 + 0.6 * self.loud
            else:
                glow = 0.4 - 0.25 * i + 0.3 * self.loud  # subtle keeps more base light = less contrast
            v = min(1.0, max(self.pulse, glow, (0.4 + 0.6 * i) * bass_hit, 0.9 * self.white))
            self.level = v
            rgb = np.array(colorsys.hsv_to_rgb(self.hue, 1 - 0.7 * self.white, v ** 2))  # v**2: perceived brightness
        m = rgb.max()
        if m < c["min_bright"]:  # glow floor keeps current hue
            rgb = rgb / m * c["min_bright"] if m > 1e-6 else np.array(colorsys.hsv_to_rgb(self.hue, 1, c["min_bright"]))
        out = to8(rgb, c["white_balance"])
        if offset > 0:  # delay line so lights match speakers with output lag
            self.out.append((now, out))
            while len(self.out) > 1 and self.out[1][0] <= now - offset:
                self.out.popleft()
            return self.out[0][1]
        return out


# ---------------------------------------------------------------- capture loops


def make_grabber():
    """Primary monitor, BGRA -> RGB, downsampled 12x. Returns None when the screen hasn't changed."""
    try:
        import dxcam  # DXGI desktop duplication: several x faster than GDI, only returns new frames

        cam, retry = dxcam.create(output_color="BGRA"), 0.0
        recent, last = {}, None  # fingerprints of recent frames (insertion order = age)

        def grab():
            nonlocal cam, retry, last
            try:
                f = cam.grab()
            except Exception:  # fullscreen game mode switch / alt-tab killed the duplication
                # dxcam keeps one camera per output and create() hands the dead one back unless released
                with contextlib.suppress(Exception):
                    cam.release()
                if time.monotonic() > retry:  # create() sleeps 0.1 s: don't stall the audio loop every hop
                    retry = time.monotonic() + 0.5
                    with contextlib.suppress(Exception):  # fails mid-transition: next call retries
                        cam = dxcam.create(output_color="BGRA")
                return None
            if f is None:
                return None
            small = f[::12, ::12, 2::-1]
            # Exclusive-fullscreen games (measured, CS:GO): DXGI returns live frames interleaved ~50 % with one
            # frozen old frame, so the strip flickered between scenes. Live frames never repeat an older frame
            # byte for byte: an exact repeat that isn't the last frame is that stale image. Skip it.
            key = hash(small[::4, ::4].tobytes())
            stale = key in recent and key != last
            recent.pop(key, None)
            recent[key] = None  # refresh: a stale frame that keeps coming back stays known
            if len(recent) > 32:
                del recent[next(iter(recent))]
            if stale:
                return None
            last = key
            return small

        return grab
    except Exception:
        if sys.platform == "win32":  # GDI sees black in fullscreen games: make the fallback visible in the log
            logging.exception("dxcam unavailable, using GDI capture")
        import mss  # Linux (X11), macOS (needs Screen Recording permission), Windows GDI fallback

        s = mss.MSS()
        return lambda: np.asarray(s.grab(s.monitors[1]))[::12, ::12, 2::-1]


def screen_loop(send, stop, cfg, fps=60):
    sync = ScreenSync(cfg)
    grab = make_grabber()
    while not stop.is_set():
        t = time.perf_counter()
        try:
            frame = grab()
        except Exception:  # display mode change / sleep / UAC screen: rebuild capture
            frame = None
            time.sleep(0.5)
            grab = make_grabber()
        send(sync.step(frame, time.perf_counter()))
        time.sleep(max(0.0, 1 / fps - (time.perf_counter() - t)))


def fade_loop(send, stop, cfg, fps=40):
    """Whole strip glides around the colour wheel. Speed 1..10 = 60 s .. 6 s per cycle.
    Hue advances incrementally, so changing speed mid-fade never jumps."""
    hue, last = 0.0, time.perf_counter()
    while not stop.is_set():
        now = time.perf_counter()
        hue = (hue + (now - last) * cfg["speed"] / 60) % 1
        last = now
        send(to8(colorsys.hsv_to_rgb(hue, 1, 1), cfg["white_balance"]))
        time.sleep(1 / fps)


def av_mix(screen_rgb8, level, min_bright, intensity):
    """Music + screen (Ambilight "Lumina": audio dynamics x video colours). Colour from the screen;
    brightness = screen brightness modulated by the music, so a dark film scene stays dim on loud audio.
    Screen brightness floors at 0.3 so beats still show in dark music videos. depth 0.4..1 by intensity."""
    s = np.asarray(screen_rgb8, float) / 255
    col = s / s.max() if s.max() > 0 else np.ones(3)
    depth = 0.4 + 0.6 * intensity
    return to8(col * max(max(s.max(), 0.3) * (1 - depth + depth * level ** 2), min_bright))


def follow(env, x, dt, attack=0.07, release=0.35):
    """Attack/release envelope: game audio (shots, explosions) swells the brightness within ~150 ms
    and lets it fall back over ~0.8 s, instead of beat-pulse jumps between two frames."""
    return env + (x - env) * (1 - math.exp(-dt / (attack if x > env else release)))


def av_loop(send, stop, cfg):
    music_loop(send, stop, cfg, screen=True)


def capture_device(sc, speaker):
    """What the PC is playing: WASAPI loopback (Windows) / PulseAudio-PipeWire monitor (Linux).
    macOS has no loopback: use a virtual device such as BlackHole if installed, else the microphone."""
    try:
        return sc.get_microphone(str(speaker), include_loopback=True)
    except Exception:
        mics = sc.all_microphones()
        return next((m for m in mics if "blackhole" in m.name.lower()), None) or sc.default_microphone()


def music_loop(send, stop, cfg, screen=False):
    import warnings

    # grabber first: soundcard's import sets this thread's COM mode and dxcam's import then fails
    # ("Cannot change thread mode"), silently falling back to GDI, which sees black in fullscreen games
    ss, grab = (ScreenSync(cfg), make_grabber()) if screen else (None, None)
    env = 0.0  # music level envelope for Music + Screen
    import soundcard as sc

    warnings.filterwarnings("ignore", category=sc.SoundcardRuntimeWarning)  # silence = "discontinuity"
    sync = MusicSync(cfg)
    while not stop.is_set():
        speaker = sc.default_speaker().name
        mic = capture_device(sc, speaker)
        with mic.recorder(samplerate=48000, channels=2, blocksize=512) as rec:
            check = time.monotonic()
            while not stop.is_set():
                now = time.perf_counter()
                rgb = sync.step(rec.record(numframes=512).mean(axis=1), now)
                if grab:  # dxcam returns None when nothing changed, so this costs little per hop
                    try:
                        frame = grab()
                    except Exception:  # display mode change: rebuild capture
                        frame, grab = None, make_grabber()
                    env = follow(env, sync.level, 512 / 48000)
                    rgb = av_mix(ss.step(frame, now), env, cfg["min_bright"], cfg["intensity"])
                send(rgb)
                if time.monotonic() - check > 2:  # follow output device switches (headphones etc.)
                    check = time.monotonic()
                    if sc.default_speaker().name != speaker:
                        break
