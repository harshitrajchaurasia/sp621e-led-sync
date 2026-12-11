// Screen + music analysis for a single-colour strip: a line-by-line port of sync.py (desktop app).
// Pure functions/classes, no DOM: runs in the browser and in node (sync.test.mjs).
// Design notes and sources: screen-sync-research.md, music-sync-research.md.

export const DEFAULTS = {
  screen_style: "vibrant", // vibrant = dominant colour, average = plain mean
  music_style: "visualizer", // visualizer | auto | spectrum | energy
  smooth_ms: 120, // screen smoothing time constant
  saturation: 3.0, // 1 = as on screen, higher = punchier (3 = max: tested best on a real strip)
  boost: 3.0, // screen brightness lift: 1 = follow screen, 3 = mids near full
  min_bright: 0.05, // floor so dark scenes / quiet music still glow
  sensitivity: 5, // beat sensitivity 1..10
  intensity: 0.7, // 0 subtle .. 1 intense
  palette: "auto", // auto | party | warm | cool | neon
  offset_ms: 0, // light timing: >0 later (speaker lag), <0 beats fire earlier
  speed: 2, // built-in effect speed 1..10; also Colour fade pace
  length: 30, // built-in effect pattern length 1..150
  white_balance: [1, 1, 1],
};

const mod = (a, n) => ((a % n) + n) % n; // Python-style modulo
const clamp = (x, lo, hi) => Math.min(Math.max(x, lo), hi);

export const LUT = Float32Array.from({ length: 256 }, (_, i) => {
  const v = i / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
});

export function to8(rgb, wb = [1, 1, 1]) {
  return rgb.map((c, i) => Math.round(clamp(c * wb[i], 0, 1) * 255));
}

export function hsvToRgb(h, s, v) {
  if (s === 0) return [v, v, v];
  let i = Math.floor(h * 6);
  const f = h * 6 - i, p = v * (1 - s), q = v * (1 - s * f), t = v * (1 - s * (1 - f));
  i = mod(i, 6);
  return [[v, t, p], [q, v, p], [p, v, t], [p, q, v], [t, p, v], [v, p, q]][i];
}

export function rgbToHsv(r, g, b) {
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
  if (mx === mn) return [0, 0, mx];
  const d = mx - mn, s = d / mx;
  const rc = (mx - r) / d, gc = (mx - g) / d, bc = (mx - b) / d;
  const h = r === mx ? bc - gc : g === mx ? 2 + rc - bc : 4 + gc - rc;
  return [mod(h / 6, 1), s, mx];
}

// Time-based exponential smoothing. A large jump that persists `cutHold` s = scene cut: snap with
// cutTau. Shorter jumps (muzzle flash, lightning) get normal smoothing, so they can't flash the strip.
export class Smoother {
  // two exponential stages of tau/2: changes ease in (no first-frame jump) and still land fast
  constructor() { this.value = null; this.mid = null; this.t = null; this.jump = null; }
  update(target, tau, now, cutTau = null, cutDist = 0.3, cutHold = 0.04) {
    if (this.value === null) { this.value = [...target]; this.mid = [...target]; this.t = now; return this.value; }
    const dt = Math.max(now - this.t, 0);
    this.t = now;
    const far = Math.max(...target.map((x, i) => Math.abs(x - this.value[i]))) > cutDist;
    if (cutTau !== null && far) {
      if (this.jump === null) this.jump = now;
      if (now - this.jump >= cutHold) tau = Math.min(tau, cutTau);
    } else this.jump = null;
    const a = tau > 0 ? 1 - Math.exp(-2 * dt / tau) : 1;
    this.mid = this.mid.map((v, i) => v + (target[i] - v) * a);
    this.value = this.value.map((v, i) => v + (this.mid[i] - v) * a);
    return this.value;
  }
}

// ------------------------------------------------------------------ screen

const linspaceAbs = (n) => Float32Array.from({ length: n }, (_, i) => Math.abs(n > 1 ? -1 + (2 * i) / (n - 1) : -1));

// img = {data: RGBA bytes, width, height} (ImageData). Returns [colour with max channel 1, brightness 0..1, pick].
export function analyzeFrame(img, vibrant = true, prev = null) {
  const { data, width: W, height: H } = img;
  const lin = new Float32Array(W * H * 3);
  for (let i = 0, j = 0; i < W * H; i++, j += 4) {
    lin[i * 3] = LUT[data[j]]; lin[i * 3 + 1] = LUT[data[j + 1]]; lin[i * 3 + 2] = LUT[data[j + 2]];
  }
  // letterbox / pillarbox: drop near-black edge rows/cols, unless the whole scene is just dark
  const rowM = new Float32Array(H), colM = new Float32Array(W);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const k = (y * W + x) * 3, m = lin[k] + lin[k + 1] + lin[k + 2];
    rowM[y] += m; colM[x] += m;
  }
  const rows = [], cols = [];
  rowM.forEach((m, y) => m / (W * 3) > 0.003 && rows.push(y));
  colM.forEach((m, x) => m / (H * 3) > 0.003 && cols.push(x));
  let y0 = 0, y1 = H - 1, x0 = 0, x1 = W - 1;
  if (!(rows.length < H * 0.2 || cols.length < W * 0.2)) {
    [y0, y1, x0, x1] = [rows[0], rows[rows.length - 1], cols[0], cols[cols.length - 1]];
  }
  const h = y1 - y0 + 1, w = x1 - x0 + 1, n = h * w;
  // the strip sits behind the screen edges, so edge pixels count more
  const ey = linspaceAbs(h), ex = linspaceAbs(w);
  const px = new Float32Array(n * 3), wt = new Float32Array(n);
  let bsum = 0, wsum = 0;
  for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
    const k = ((y + y0) * W + x + x0) * 3;
    px[i * 3] = lin[k]; px[i * 3 + 1] = lin[k + 1]; px[i * 3 + 2] = lin[k + 2];
    wt[i] = 0.25 + 0.75 * Math.max(ex[x], ey[y]);
    bsum += wt[i] * Math.max(lin[k], lin[k + 1], lin[k + 2]);
    wsum += wt[i];
  }
  const bright = (bsum / wsum) ** (1 / 2.2);
  let col, pick = null;
  if (vibrant) {
    const m = Math.ceil(n / 2), p = new Float32Array(m * 3), pw = new Float32Array(m); // half the pixels
    for (let i = 0; i < m; i++) {
      for (let c = 0; c < 3; c++) p[i * 3 + c] = Math.sqrt(px[i * 6 + c]); // sqrt of linear ~ perceptual
      pw[i] = wt[i * 2];
    }
    const [cents, shares] = kmeans(p, pw);
    pick = pickCluster(cents, shares, prev);
    col = pick.map((v) => v * v);
  } else {
    col = [0, 0, 0];
    for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) col[c] += px[i * 3 + c] * wt[i];
    col = col.map((v) => v / wsum);
  }
  const mx = Math.max(...col);
  if (mx < 1e-6) return [[1, 1, 1], bright, pick]; // pure black: neutral, so the glow floor still shows
  return [col.map((v) => v / mx), bright, pick];
}

// Weighted k-means, deterministic farthest-point seeds. p = flat [r,g,b,...]. Returns [centres, shares].
export function kmeans(p, w, k = 4, iters = 6) {
  const n = w.length, d2 = (i, c) => (p[i * 3] - c[0]) ** 2 + (p[i * 3 + 1] - c[1]) ** 2 + (p[i * 3 + 2] - c[2]) ** 2;
  let ws = 0;
  const mean = [0, 0, 0];
  for (let i = 0; i < n; i++) { ws += w[i]; for (let c = 0; c < 3; c++) mean[c] += w[i] * p[i * 3 + c]; }
  const cs = [mean.map((v) => v / ws)];
  const d = Float32Array.from({ length: n }, (_, i) => d2(i, cs[0]));
  for (let j = 1; j < k; j++) {
    let a = 0;
    for (let i = 1; i < n; i++) if (d[i] > d[a]) a = i;
    cs.push([p[a * 3], p[a * 3 + 1], p[a * 3 + 2]]);
    for (let i = 0; i < n; i++) d[i] = Math.min(d[i], d2(i, cs[j]));
  }
  let tot = new Float64Array(k);
  for (let it = 0; it < iters; it++) {
    tot = new Float64Array(k);
    const sums = Array.from({ length: k }, () => [0, 0, 0]);
    for (let i = 0; i < n; i++) {
      let best = 0, bd = Infinity;
      for (let j = 0; j < k; j++) { const dd = d2(i, cs[j]); if (dd < bd) { bd = dd; best = j; } }
      tot[best] += w[i];
      for (let c = 0; c < 3; c++) sums[best][c] += w[i] * p[i * 3 + c];
    }
    for (let j = 0; j < k; j++) if (tot[j] > 0) cs[j] = sums[j].map((v) => v / tot[j]);
  }
  const t = tot.reduce((a, b) => a + b, 0);
  return [cs, [...tot].map((v) => v / t)];
}

// Ambit-style scoring: big share wins; bright + saturated clusters get a bonus only if they cover > 10 %
// (no UI specks); plus a continuity bonus for the colour shown last (stops flip-flop).
export function pickCluster(cents, shares, prev) {
  let best = cents[0], top = -1;
  cents.forEach((c, j) => {
    const s = shares[j], v = Math.max(...c), sat = v > 0 ? (v - Math.min(...c)) / v : 0;
    let score = 2 * s ** 0.6;
    if (v > 0.1 && sat > 0.15 && s > 0.1) score += sat + 1.3 * v ** 1.5;
    if (prev) score += 0.5 * Math.max(0, 1 - Math.hypot(c[0] - prev[0], c[1] - prev[1], c[2] - prev[2]) / Math.sqrt(3));
    if (score > top) { best = c; top = score; }
  });
  return best;
}

export class ScreenSync {
  constructor(cfg) { this.cfg = cfg; this.smooth = new Smoother(); this.last = null; this.pick = null; }
  // img = new downsampled frame, or null (no new frame: keep smoothing toward last target)
  step(img, now) {
    const c = this.cfg;
    if (img) {
      let col, bright;
      [col, bright, this.pick] = analyzeFrame(img, c.screen_style === "vibrant", this.pick);
      bright = 1 - (1 - bright) ** c.boost; // lift mids, 0 and 1 stay put
      const b = Math.max(bright, c.min_bright);
      this.last = col.map((v) => v ** c.saturation * b);
    }
    if (!this.last) return [0, 0, 0];
    return to8(this.smooth.update(this.last, c.smooth_ms / 1000, now, 0.08), c.white_balance);
  }
}

// Music + screen (Ambilight "Lumina"): colour from the screen, brightness = screen brightness x music.
// attack/release envelope: game audio swells brightness within ~150 ms instead of jumping
export const follow = (env, x, dt, attack = 0.07, release = 0.35) => env + (x - env) * (1 - Math.exp(-dt / (x > env ? attack : release)));

export function avMix(screen8, level, minBright, intensity) {
  const s = screen8.map((v) => v / 255), m = Math.max(...s);
  const col = m > 0 ? s.map((v) => v / m) : [1, 1, 1];
  const depth = 0.4 + 0.6 * intensity;
  const b = Math.max(Math.max(m, 0.3) * (1 - depth + depth * level ** 2), minBright);
  return to8(col.map((v) => v * b));
}

// Whole strip glides around the colour wheel; speed 1..10 = 60 s .. 6 s per cycle.
export class Fade {
  constructor(cfg) { this.cfg = cfg; this.hue = 0; this.last = null; }
  step(now) {
    if (this.last !== null) this.hue = mod(this.hue + (now - this.last) * this.cfg.speed / 60, 1);
    this.last = now;
    return to8(hsvToRgb(this.hue, 1, 1), this.cfg.white_balance);
  }
}

// ------------------------------------------------------------------ music

// In-place radix-2 FFT (re, im of length n = power of two).
function makeFFT(n) {
  const rev = new Uint32Array(n), bits = Math.log2(n);
  for (let i = 0; i < n; i++) rev[i] = parseInt(i.toString(2).padStart(bits, "0").split("").reverse().join(""), 2);
  const cos = Float64Array.from({ length: n / 2 }, (_, i) => Math.cos((-2 * Math.PI * i) / n));
  const sin = Float64Array.from({ length: n / 2 }, (_, i) => Math.sin((-2 * Math.PI * i) / n));
  return (re, im) => {
    for (let i = 0; i < n; i++) if (rev[i] > i) {
      [re[i], re[rev[i]]] = [re[rev[i]], re[i]]; [im[i], im[rev[i]]] = [im[rev[i]], im[i]];
    }
    for (let size = 2; size <= n; size *= 2) {
      const half = size / 2, step = n / size;
      for (let s = 0; s < n; s += size) for (let j = 0; j < half; j++) {
        const a = s + j, b = a + half, c = cos[j * step], d = sin[j * step];
        const tr = re[b] * c - im[b] * d, ti = re[b] * d + im[b] * c;
        re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
      }
    }
  };
}

const meanStd = (a) => {
  if (!a.length) return [0, 0];
  const m = a.reduce((x, y) => x + y, 0) / a.length;
  return [m, Math.sqrt(a.reduce((x, y) => x + (y - m) ** 2, 0) / a.length)];
};

// Percussive onset in one frequency range: positive jump in log band energy above mean + k*std of recent
// flux, never below `floor` (0.7 ~ 3 dB); within 15 dB of recent hits; lockout stops double fires.
class Onset {
  constructor(freqs, lo, hi, lockout, floor = 0.7) {
    this.band = []; freqs.forEach((f, i) => f >= lo && f < hi && this.band.push(i));
    this.lockout = lockout; this.floor = floor;
    this.prev = null; this.peak = 1e-12; this.hist = []; this.last = -1; this.count = 0;
  }
  step(mag, now, k, active) {
    let energy = 0;
    for (const i of this.band) energy += mag[i] * mag[i];
    this.peak = Math.max(energy, this.peak * 0.999);
    active = active && energy > 0.03 * this.peak;
    const loge = Math.log(energy + 1e-12);
    const flux = this.prev === null ? 0 : Math.max(loge - this.prev, 0);
    this.prev = loge;
    const [m, s] = this.hist.length ? meanStd(this.hist) : [0, 0];
    const thresh = Math.max(m + k * s, this.floor);
    this.hist.push(flux); if (this.hist.length > 140) this.hist.shift();
    const hit = this.hist.length > 20 && active && flux > thresh && now - this.last > this.lockout;
    if (hit) { this.last = now; this.count++; }
    return hit;
  }
}

// Causal beat tracker (BTrack / Davies-Plumbley family), everything in frames (one frame = one hop).
export class Tempo {
  constructor(fr) {
    this.fr = fr; this.odf = []; this.maxlen = Math.floor(6 * fr);
    this.lags = [];
    for (let l = Math.floor((fr * 60) / 190); l <= Math.floor((fr * 60) / 60); l++) this.lags.push(l);
    this.prior = this.lags.map((l) => Math.exp(-0.5 * (Math.log2((60 * fr) / l / 120) / 0.8) ** 2));
    this.period = null; this.cand = null; this.next = null; this.n = 0; this.conf = 0; this.count = 0;
  }
  bpm() { return this.period ? (60 * this.fr) / this.period : 0; }
  phase() { return this.next === null ? 0 : mod((this.n - this.next) / this.period, 1); }
  _estimate() {
    const o = this.odf, n = o.length, K = [0.1, 0.2, 0.4, 0.2, 0.1];
    const x = new Float64Array(n);
    for (let i = 0; i < n; i++) for (let j = 0; j < 5; j++) { const q = i - 2 + j; if (q >= 0 && q < n) x[i] += K[j] * o[q]; }
    const mean = x.reduce((a, b) => a + b, 0) / n;
    let e = 1e-12;
    for (let i = 0; i < n; i++) { x[i] -= mean; e += x[i] * x[i]; }
    if (e < 1e-6) return; // silence: keep the last tempo
    const ac = (l) => { let s = 0; for (let i = l; i < n; i++) s += x[i] * x[i - l]; return ((s / e) * n) / (n - l); };
    const a1 = this.lags.map(ac);
    const a2 = this.lags.map((l) => (2 * l < n - 50 ? ac(2 * l) : 0));
    const score = a1.map((a, j) => (a + 0.5 * Math.max(a2[j], 0)) * this.prior[j]);
    let i = 0;
    score.forEach((s, j) => { if (s > score[i]) i = j; });
    this.conf = 0.8 * this.conf + 0.2 * Math.max(a1[i], 0);
    let p;
    if (i > 0 && i < score.length - 1) {
      const [y0, y1, y2] = [score[i - 1], score[i], score[i + 1]];
      const d = (0.5 * (y0 - y2)) / (y0 - 2 * y1 + y2 + 1e-12);
      p = this.lags[i] + clamp(d, -0.5, 0.5);
    } else p = this.lags[i];
    if (this.period === null || Math.abs(p / this.period - 1) < 0.06) {
      this.period = this.period === null ? p : 0.8 * this.period + 0.2 * p;
      this.cand = null;
    } else if (this.cand !== null && Math.abs(p / this.cand - 1) < 0.06) {
      this.period = p; this.cand = null; // confirmed tempo change
    } else this.cand = p;
    // phase: which offset (frames since last beat) best fits a comb of 4 beats into recent onsets
    const P = this.period, W = [1, 0.8, 0.6, 0.4];
    let bestPh = 0, bestS = -Infinity;
    for (let ph = 0; ph < Math.floor(P); ph++) {
      let s = 0;
      W.forEach((w, j) => { s += w * x[Math.max(n - 1 - ph - Math.round(j * P), 0)]; });
      if (s > bestS) { bestS = s; bestPh = ph; }
    }
    const pred = this.n - bestPh + P;
    if (this.next === null) this.next = pred;
    else {
      const err = mod(pred - this.next + P / 2, P) - P / 2; // compare against the nearest beat
      this.next += Math.abs(err) > 0.25 * P ? err : 0.5 * err;
    }
  }
  step(onset, lead = 0) {
    this.odf.push(onset); if (this.odf.length > this.maxlen) this.odf.shift();
    this.n++;
    if (this.odf.length >= 3 * this.fr && this.n % 12 === 0) this._estimate();
    if (this.next !== null && this.n + lead >= this.next) {
      this.next += this.period * Math.ceil((this.n + lead - this.next + 1e-9) / this.period);
      this.count++;
      return true;
    }
    return false;
  }
}

// palettes by arousal (calm -> blue, energetic -> warm, saturated); fixed palettes = user choice
const PALETTES = [[0.6, 0.68, 0.76, 0.52], [0.5, 0.83, 0.58, 0.92], [0.0, 0.08, 0.94, 0.13, 0.88]];
const FIXED_PALETTES = {
  party: [0.0, 0.33, 0.66, 0.83, 0.13, 0.5], warm: [0.0, 0.05, 0.1, 0.95, 0.9],
  cool: [0.5, 0.55, 0.62, 0.7, 0.78], neon: [0.83, 0.5, 0.92, 0.3, 0.58],
};

// Audio hops -> colour. auto: beat-tracked pulse, colour steps on bars, palette from energy, white accents,
// breakdown breathing, drop flash. visualizer: notes (chroma on the circle of fifths) -> hue, loudness + every
// onset -> brightness. spectrum: bass/mid/treble -> R/G/B. energy: loudness + spectral centroid.
export class MusicSync {
  static SQUELCH = 10 ** (-55 / 20);
  static MAX_FLASHES = 3; // per second: photosensitivity guideline

  constructor(cfg, sr = 48000, nfft = 2048, hop = 512) {
    this.cfg = cfg; this.sr = sr; this.fr = sr / hop; this.nfft = nfft;
    this.buf = new Float64Array(nfft);
    this.win = Float64Array.from({ length: nfft }, (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (nfft - 1)));
    this.fft = makeFFT(nfft); this.re = new Float64Array(nfft); this.im = new Float64Array(nfft);
    const nb = nfft / 2 + 1;
    this.freqs = Float64Array.from({ length: nb }, (_, i) => (i * sr) / nfft);
    this.mag = new Float64Array(nb);
    const f = this.freqs, inb = (lo, hi) => { const a = []; f.forEach((x, i) => x >= lo && x < hi && a.push(i)); return a; };
    this.bands = [inb(20, 250), inb(250, 2000), inb(2000, 12000)];
    // 24 log-spaced bands 40 Hz..16 kHz for the onset-strength function (SuperFlux-style)
    const edges = [];
    for (let j = 0; j < 25; j++) {
      const v = 40 * (16000 / 40) ** (j / 24);
      let idx = f.findIndex((x) => x >= v); if (idx < 0) idx = nb;
      edges.push(j && idx <= edges[j - 1] ? edges[j - 1] + 1 : idx);
    }
    this.edges = edges;
    // visualizer: own 8192 window (5.9 Hz bins: a semitone apart from ~120 Hz up), 130 Hz..4 kHz bins' pitch class
    // placed on the circle of fifths (related keys = near hues)
    const CN = 8192;
    this.cbuf = new Float64Array(CN); this.cre = new Float64Array(CN); this.cim = new Float64Array(CN); this.cfft = makeFFT(CN);
    this.cwin = Float64Array.from({ length: CN }, (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (CN - 1)));
    this.cbins = []; this.ccos = []; this.csin = [];
    for (let i = 0; i <= CN / 2; i++) {
      const fr = (i * sr) / CN;
      if (fr <= 130 || fr >= 4000) continue;
      const a = (2 * Math.PI * mod(Math.round(12 * Math.log2(fr / 440)) * 7, 12)) / 12;
      this.cbins.push(i); this.ccos.push(Math.cos(a)); this.csin.push(Math.sin(a));
    }
    this.hx = this.hy = this.kx = this.ky = 0; this.fluxAvg = 1e-3; this.spark = 0; this.vhue = 0; this.vhit = -1;
    this.pthr = 2; // pop threshold (onset strength / its 1 s average), adapts per song
    this.blong = [1e-6, 1e-6, 1e-6]; this.batt = [0, 0, 0]; // per-band long average / fast follower (MilkDrop)
    this.gpeak = 0; this.gfall = 0; // cava gravity fall-off
    this.prevLog = null;
    this.kick = new Onset(f, 40, 160, 0.2);
    this.accent = new Onset(f, 180, 16000, 0.12);
    this.tempo = new Tempo(this.fr);
    this.gain = [1e-6, 1e-6, 1e-6]; this.energy = [0, 0, 0];
    this.loud = 0; this.long = 0; this.peak = 1e-6; this.density = 0; this.arousal = 0.5; this.tier = 1;
    this.posKick = [0, 0, 0, 0]; this.pulse = 0; this.white = 0; this.bassSlow = 0;
    this.hue = this.target = PALETTES[1][0]; this.palI = 0;
    this.flashes = []; this.lastKick = -10; this.out = []; this.drops = 0; this.level = 0; this.t = null;
  }

  get beats() { return this.tempo.count; }

  flashOk(now) {
    while (this.flashes.length && now - this.flashes[0] > 1) this.flashes.shift();
    if (this.flashes.length < MusicSync.MAX_FLASHES) { this.flashes.push(now); return true; }
    return false;
  }

  // hop: mono float samples (typically 512). Returns rgb8.
  step(hop, now) {
    const c = this.cfg, N = this.nfft, n = hop.length;
    const dt = this.t === null ? 0 : now - this.t;
    this.t = now;
    this.buf.copyWithin(0, n); this.buf.set(hop, N - n);
    for (let i = 0; i < N; i++) { this.re[i] = this.buf[i] * this.win[i]; this.im[i] = 0; }
    this.fft(this.re, this.im);
    const mag = this.mag, nb = mag.length;
    for (let i = 0; i < nb; i++) mag[i] = Math.hypot(this.re[i], this.im[i]);
    let ss = 0;
    for (let i = N - 1024; i < N; i++) ss += this.buf[i] ** 2;
    const rms = Math.sqrt(ss / 1024), on = rms > MusicSync.SQUELCH;

    // per-band energy with peak-following auto-gain (~8 s memory) and rise/decay filtering
    const e = this.bands.map((b) => Math.sqrt(b.reduce((a, i) => a + mag[i] ** 2, 0) / b.length));
    this.gain = e.map((x, j) => Math.max(x, this.gain[j] * Math.exp(-dt / 8)));
    const en = on ? e.map((x, j) => clamp(x / (this.gain[j] + 1e-9), 0, 1)) : [0, 0, 0];
    const rise = 1 - Math.exp(-dt / 0.02), fall = 1 - Math.exp(-dt / 0.15);
    this.energy = this.energy.map((x, j) => x + (en[j] - x) * (en[j] > x ? rise : fall));
    const loud = 0.5 * en[0] + 0.3 * en[1] + 0.2 * en[2];
    this.loud += (loud - this.loud) * (loud > this.loud ? rise : fall);

    // onset strength: positive log-band flux vs max-filtered previous frame (SuperFlux)
    const E = this.edges, logb = [];
    for (let j = 0; j < 24; j++) {
      let s = 0;
      for (let i = E[j]; i < E[j + 1]; i++) s += mag[i] ** 2;
      logb.push(Math.log(s / (E[j + 1] - E[j]) + 1e-10));
    }
    if (!this.prevLog) this.prevLog = logb;
    const pl = this.prevLog;
    let flux = 0;
    for (let j = 0; j < 24; j++) {
      const mx = Math.max(pl[j], j < 23 ? pl[j + 1] : -Infinity, j > 0 ? pl[j - 1] : -Infinity);
      flux += Math.max(logb[j] - mx, 0);
    }
    this.prevLog = logb;
    const strength = on ? flux / 24 : 0;

    const k = 3 - 0.2 * c.sensitivity;
    const kick = this.kick.step(mag, now, k, on);
    const acc = this.accent.step(mag, now, k, on);
    this.density += ((kick + acc) * this.fr - this.density) * (1 - Math.exp(-dt / 4));

    // arousal = relative loudness + onset density + tempo (all slow), palette tier with hysteresis
    this.long += (rms - this.long) * (1 - Math.exp(-dt / 3));
    this.peak = Math.max(this.long, this.peak * Math.exp(-dt / 30));
    const bpm = this.tempo.bpm();
    const a = 0.4 * (this.long / this.peak) + 0.3 * Math.min(this.density / 6, 1) + 0.3 * clamp((bpm - 80) / 70, 0, 1);
    this.arousal += (a - this.arousal) * (1 - Math.exp(-dt / 2));

    const offset = (c.offset_ms ?? 0) / 1000;
    const beat = this.tempo.step(strength, Math.max(0, -offset) * this.fr);
    const P = (this.tempo.period || this.fr / 2) / this.fr;
    const rhythmic = this.tempo.conf > 0.15 && on;
    const breakdown = now - this.lastKick > Math.max(2, 4 * P);
    const I = c.intensity ?? 0.7;
    const fixed = FIXED_PALETTES[c.palette ?? "auto"];
    const palette = (tier) => fixed || PALETTES[tier];
    this.bassSlow += (this.energy[0] - this.bassSlow) * (1 - Math.exp(-dt / 1));
    const bassHit = clamp((this.energy[0] - this.bassSlow) * 2.5, 0, 1);
    this.pulse *= Math.exp(-dt / Math.max(0.08, 0.3 * P));
    this.white *= Math.exp(-dt / (this.drops && this.white > 0.6 ? 0.25 : 0.1));
    const p0 = this.pulse; // visualizer: pulse rising this hop = pop
    if (kick) {
      if (breakdown && this.lastKick > 0 && I >= 0.3 && this.flashOk(now)) { // kick back = drop
        this.drops++; this.white = 1; this.palI++;
        this.target = palette(2)[this.palI % palette(2).length];
      }
      this.lastKick = now;
      this.posKick = this.posKick.map((v) => v * 0.97);
      this.posKick[mod(Math.round(this.tempo.count + this.tempo.phase()), 4)] += 1;
    }
    const down = this.posKick.indexOf(Math.max(...this.posKick));
    if (beat && rhythmic && !breakdown) {
      if (this.flashOk(now)) this.pulse = 0.75 + 0.25 * I;
      if (mod(this.tempo.count - down, 4) === 0) {
        const t = this.arousal < 0.35 ? 0 : this.arousal > 0.65 ? 2 : 1;
        if (t !== this.tier && Math.abs(this.arousal - 0.5) > 0.1) this.tier = t;
      }
      const every = Math.max(1, Math.trunc([8, 4, 2][this.tier] * (I < 0.34 ? 2 : I < 0.67 ? 1 : 0.5)));
      if (mod(this.tempo.count - down, every) === 0) {
        const pal = palette(this.tier);
        this.palI++;
        this.target = pal[this.palI % pal.length];
      }
    } else if (acc && rhythmic && I >= 0.5) { // off-beat hit (snare/clap): short white accent
      const ph = this.tempo.phase();
      if (ph > 0.25 && ph < 0.75 && this.flashOk(now)) this.white = Math.max(this.white, 0.6);
    }

    const d = mod(this.target - this.hue + 0.5, 1) - 0.5; // glide the short way round the wheel
    this.hue = mod(this.hue + d * (1 - Math.exp(-dt / (0.06 + 0.6 * (1 - I)))), 1);

    let rgb;
    if (c.music_style === "spectrum") {
      rgb = this.energy.map((x) => clamp(x ** 1.5 * (0.7 + 0.3 * this.pulse) * 1.2, 0, 1));
      this.level = Math.max(...rgb);
    } else if (c.music_style === "visualizer") { // reacts to everything: notes/chords -> hue, loudness + every hit -> brightness
      // MilkDrop: each band vs its own ~4 s average (1 = usual level), so vocals and hats count like the kick
      if (on) this.blong = this.blong.map((l, j) => l + (e[j] - l) * (1 - Math.exp(-dt / 4)));
      const rel = on ? e.map((x, j) => x / this.blong[j]) : [0, 0, 0];
      this.batt = this.batt.map((b, j) => b + (rel[j] - b) * (1 - Math.exp(-dt / (rel[j] > b ? 0.02 : 0.05))));
      const drive = [0.45, 0.35, 0.2].reduce((acc, w, j) => acc + w * clamp((this.batt[j] - 0.7) / 1.3, 0, 1), 0);
      // cava gravity: hold the peak, then fall faster and faster (natural drop, no flicker)
      this.gfall += 0.028 * dt * 66;
      const gv = Math.max(drive, this.gpeak * (1 - this.gfall ** 2 * 2.6));
      if (gv <= drive) { this.gpeak = drive; this.gfall = 0; }
      this.fluxAvg += (strength - this.fluxAvg) * (1 - Math.exp(-dt));
      const hit = clamp(strength / (3 * this.fluxAvg + 1e-6) - 0.3, 0, 1); // any band: kick, snare, hat, vocal onset
      this.spark = Math.max(hit, this.spark * Math.exp(-dt / 0.08));
      const CN = this.cbuf.length;
      this.cbuf.copyWithin(0, n); this.cbuf.set(hop, CN - n);
      for (let i = 0; i < CN; i++) { this.cre[i] = this.cbuf[i] * this.cwin[i]; this.cim[i] = 0; }
      this.cfft(this.cre, this.cim);
      let wx = 0, wy = 0, ws = 1e-12;
      this.cbins.forEach((b, j) => { const w = this.cre[b] ** 2 + this.cim[b] ** 2; wx += w * this.ccos[j]; wy += w * this.csin[j]; ws += w; });
      const g = 1 - Math.exp(-dt / 0.25); // chord colour (0.25 s average: chords, not single notes)
      this.hx += (wx / ws - this.hx) * g; this.hy += (wy / ws - this.hy) * g;
      // chords relative to the song key (20 s chroma average), spread x3: chord changes = clear colour changes
      const ak = 1 - Math.exp(-dt / 20);
      this.kx += (this.hx - this.kx) * ak; this.ky += (this.hy - this.ky) * ak;
      const key = Math.atan2(this.ky, this.kx) / (2 * Math.PI);
      const chord = mod(Math.atan2(this.hy, this.hx) / (2 * Math.PI) - key + 0.5, 1) - 0.5;
      const tgt = mod(key + Math.min(0.5, Math.max(-0.5, 3 * chord)), 1);
      // pop: a hit (kick, or strong snare/clap) flashes full and snaps to the chord colour;
      // between hits the colour holds (drifts over 1.5 s) and brightness breathes with the bands
      // every song pops on ITS strongest moments (kicks, piano attacks, vocal syllables, guitar hits):
      // threshold rises 15 % per pop and sinks over 3.5 s otherwise -> settles near 2 pops/s,
      // cava-autosens style; floor 3x average plus beat-tracker pops catch buried drums
      const r = strength / Math.max(this.fluxAvg, 0.05); // floor: no pops from tiny wobbles in attack-free music
      this.pthr = Math.max(3, this.pthr * Math.exp(-dt / 3.5));
      if (on && r > this.pthr && now - this.vhit > 0.15 && this.flashOk(now)) { this.pulse = 1; this.pthr *= 1.15; }
      if (this.pulse > p0 + 0.2) this.vhit = now; // hit or tracked beat
      const dh = mod(tgt - this.vhue + 0.5, 1) - 0.5;
      this.vhue = mod(this.vhue + dh * (1 - Math.exp(-dt / (now - this.vhit < 0.1 ? 0.03 : 1.5))), 1);
      this.hue = this.vhue;
      const base = 0.1 * on + 0.7 * gv + (0.1 + 0.2 * I) * this.spark;
      const v = Math.min(1, Math.max(base, (0.6 + 0.4 * I) * this.pulse));
      this.level = v;
      rgb = hsvToRgb(this.hue, 1, v * v); // v**2: perceived brightness, beats stand out
    } else if (c.music_style === "energy") {
      let num = 0, den = 1e-9;
      for (let i = 0; i < nb; i++) { num += mag[i] * this.freqs[i]; den += mag[i]; }
      const target = clamp(Math.log2(Math.max(num / den, 100) / 100) / 6, 0, 1) * 0.75;
      this.hue += (target - this.hue) * (1 - Math.exp(-dt / 0.5));
      this.level = this.loud;
      rgb = hsvToRgb(mod(this.hue, 1), 1, this.loud ** 2);
    } else {
      let glow;
      if (breakdown || !rhythmic) { // no beat to lock to: breathe with loudness, drift slowly
        this.target = fixed ? fixed[Math.trunc(now / 8) % fixed.length] : mod(this.target + 0.02 * dt, 1);
        glow = 0.2 + 0.6 * this.loud;
      } else glow = 0.4 - 0.25 * I + 0.3 * this.loud;
      const v = Math.min(1, Math.max(this.pulse, glow, (0.4 + 0.6 * I) * bassHit, 0.9 * this.white));
      this.level = v;
      rgb = hsvToRgb(this.hue, 1 - 0.7 * this.white, v * v);
    }
    const m = Math.max(...rgb);
    if (m < c.min_bright) rgb = m > 1e-6 ? rgb.map((x) => (x / m) * c.min_bright) : hsvToRgb(this.hue, 1, c.min_bright);
    const out = to8(rgb, c.white_balance);
    if (offset > 0) { // delay line so lights match speakers with output lag
      this.out.push([now, out]);
      while (this.out.length > 1 && this.out[1][0] <= now - offset) this.out.shift();
      return this.out[0][1];
    }
    return out;
  }
}
