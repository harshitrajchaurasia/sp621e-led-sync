// Self-check for the web engine (same cases as test_app.py): `node docs/sync.test.mjs` prints "ok".
import assert from "node:assert/strict";
import { DEFAULTS, MusicSync, ScreenSync, Smoother, analyzeFrame, avMix, follow, rgbToHsv, Fade } from "./sync.js";

const frame = (h, w, rgb = [0, 0, 0]) => {
  const data = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < w * h; i++) data.set([...rgb, 255], i * 4);
  return { data, width: w, height: h };
};
const fill = (f, y0, y1, x0, x1, rgb) => {
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) f.data.set(rgb, (y * f.width + x) * 4);
  return f;
};
const argmax = (a) => a.indexOf(Math.max(...a));

// --- screen
let [col, bright, pick] = analyzeFrame(fill(frame(90, 160), 15, 75, 0, 160, [255, 0, 0]));
assert(argmax(col) === 0 && col[1] < 0.01 && bright > 0.95, "letterbox cropped");
const grey = () => fill(frame(90, 160, [120, 120, 120]), 0, 10, 0, 20, [0, 60, 255]);
assert(Math.min(...analyzeFrame(grey())[0]) > 0.8, "speck stays grey");
assert(Math.min(...analyzeFrame(grey(), false)[0]) > 0.8, "average stays grey");
col = analyzeFrame(fill(grey(), 0, 90, 0, 50, [0, 60, 255]))[0];
assert(argmax(col) === 2 && col[0] < 0.1, "30 % panel wins");
const evc = fill(fill(frame(90, 160, [40, 40, 40]), 0, 90, 0, 24, [255, 0, 0]), 30, 60, 44, 116, [0, 0, 255]);
assert(argmax(analyzeFrame(evc)[0]) === 0, "edges count more");
const split = (r) => fill(fill(frame(90, 160), 0, Math.trunc(90 * r), 0, 160, [255, 0, 0]), Math.trunc(90 * r), 90, 0, 160, [0, 0, 255]);
const red = analyzeFrame(split(0.6))[2];
assert(argmax(analyzeFrame(split(0.45), true, red)[0]) === 0, "hysteresis");
assert(argmax(analyzeFrame(split(0.25), true, red)[0]) === 2, "clear majority switches");
[col, bright] = analyzeFrame(fill(frame(90, 160), 0, 90, 0, 40, [90, 40, 0]));
assert(argmax(col) === 0 && col[2] < 0.05 && bright < 0.6, "dark scene keeps colour");
assert(analyzeFrame(frame(90, 160))[1] === 0, "black frame");

const cfg = { ...DEFAULTS };
assert(Math.max(...new ScreenSync(cfg).step(frame(90, 160), 0)) === Math.round(cfg.min_bright * 255), "glow floor");
const flat = new ScreenSync({ ...cfg, boost: 1 }).step(frame(90, 160, [100, 100, 100]), 0);
const lifted = new ScreenSync({ ...cfg, boost: 2 }).step(frame(90, 160, [100, 100, 100]), 0);
assert(Math.abs(flat[0] - 100) <= 1 && lifted[0] > 155 && lifted[0] < 165, `boost ${flat} ${lifted}`);
assert.deepEqual(new ScreenSync({ ...cfg, boost: 3 }).step(frame(90, 160, [255, 255, 255]), 0), [255, 255, 255]);

const sm = new Smoother();
sm.update([0, 0, 0], 0.1, 0);
assert(Math.abs(sm.update([0.2, 0, 0], 0.1, 0.1)[0] - 0.2 * (1 - Math.exp(-2)) ** 2) < 1e-9);
const sm2 = new Smoother();
sm2.update([0, 0, 0], 0.1, 0); sm2.update([1, 0, 0], 0.1, 0.017, 0.03);
assert(sm2.update([1, 0, 0], 0.1, 0.067, 0.03)[0] > 0.6, "held cut lands fast");
const ease = new Smoother();
ease.update([0, 0, 0], 0.06, 0);
const steps = Array.from({ length: 12 }, (_, i) => ease.update([1, 1, 1], 0.06, (i + 1) / 94)[0]);
assert(steps[0] < 0.1 && steps[11] > 0.9, "Game preset eases in, lands in ~120 ms");
let e = 0; const rise = Array.from({ length: 15 }, () => (e = follow(e, 1, 1 / 94)));
assert(rise[0] < 0.2 && rise[14] > 0.85 && follow(1, 0, 1 / 94) > 0.95, "av envelope");
const sm3 = new Smoother();
sm3.update([0, 0, 0], 0.1, 0); sm3.update([1, 1, 1], 0.1, 0.017, 0.03);
assert(Math.max(...sm3.update([0, 0, 0], 0.1, 0.034, 0.03)) < 0.2, "flash not snapped");

// --- music: synthetic drum kit (kick 1+3, snare 2+4, hats 8ths) over noise
const SR = 48000, HOP = 512;
let seed = 1;
const rand = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
const randn = () => Math.sqrt(-2 * Math.log(rand() + 1e-12)) * Math.cos(2 * Math.PI * rand());

function kit(seconds, volume = 1, bpm = 120, mute = null) {
  const n = Math.trunc(seconds * SR), x = Float64Array.from({ length: n }, () => 0.01 * randn());
  const beat = 60 / bpm, hits = [];
  const add = (start, dur, f) => { for (let i = Math.ceil(start * SR); i < Math.min(n, (start + dur) * SR); i++) x[i] += f(i / SR - start); };
  let j = 0;
  for (let s = 0.1; s < seconds - 0.3; s += beat, j++) {
    if (mute && s >= mute[0] && s < mute[1]) continue;
    hits.push(s);
    if (j % 2 === 0) add(s, 0.15, (u) => Math.sin(2 * Math.PI * (50 + 60 * Math.exp(-u * 30)) * u) * Math.exp(-u * 25));
    else add(s, 0.15, (u) => (0.6 * Math.sin(2 * Math.PI * 220 * u) + 0.3 * randn()) * Math.exp(-u * 30));
    for (const h of [s, s + beat / 2]) { // closed hats: 2nd difference of noise = mostly high frequencies
      let a = randn(), b = randn();
      add(h, 0.04, (u) => { const c = randn(), v = c - 2 * b + a; a = b; b = c; return 0.4 * v * Math.exp(-u * 150); });
    }
  }
  if (mute) add(mute[0], mute[1] - mute[0], (u) => 0.1 * Math.sin(2 * Math.PI * 220 * u) + 0.08 * Math.sin(2 * Math.PI * 330 * u));
  return [x.map((v) => v * volume), hits];
}

function run(x, style = "auto", extra = {}) {
  const m = new MusicSync({ ...DEFAULTS, music_style: style, ...extra });
  const outs = [], beats = [];
  for (let i = 0; i + HOP < x.length; i += HOP) {
    const n = m.beats;
    outs.push(m.step(x.subarray(i, i + HOP), (i + HOP) / SR));
    if (m.beats > n) beats.push((i + HOP) / SR);
  }
  return [m, outs, beats];
}

const timing = (beats, hits, since) => {
  const last = Math.max(...hits) + 0.1;
  return beats.filter((b) => b > since && b < last).map((b) => {
    let best = hits[0];
    for (const h of hits) if (Math.abs(h - b) < Math.abs(best - b)) best = h;
    return b - best;
  });
};

for (const [bpm, vol] of [[120, 1], [120, 0.05], [90, 1], [128, 1], [150, 1]]) {
  const [x, hits] = kit(12, vol, bpm);
  const [m, outs, beats] = run(x);
  assert(Math.abs(m.tempo.bpm() / bpm - 1) < 0.03, `tempo ${bpm} ${vol} got ${m.tempo.bpm()}`);
  const err = timing(beats, hits, 6);
  assert(err.length >= Math.round((5.5 * bpm) / 60) - 1 && Math.max(...err.map(Math.abs)) < 0.035, `timing ${bpm} ${err}`);
  assert(Math.max(...outs.map((o) => Math.max(...o))) > 200, "beats flash bright");
}
{
  const [x, hits] = kit(12, 1, 120);
  const err = timing(run(x, "auto", { offset_ms: -60 })[2], hits, 6);
  const mean = err.reduce((a, b) => a + b, 0) / err.length;
  assert(mean > -0.085 && mean < -0.035, `offset ${mean}`);
}
assert.equal(run(kit(16, 1, 124, [6, 10])[0])[0].drops, 1, "one drop");
{
  const [, outs, beats] = run(new Float64Array(SR * 2));
  assert(beats.length === 0 && Math.max(...outs.map((o) => Math.max(...o))) <= Math.round(DEFAULTS.min_bright * 255) + 1, "silence");
}
{
  const [x] = kit(10, 1, 120);
  const contrast = (o) => { const v = o.slice(o.length >> 1).map((c) => Math.max(...c)); return Math.max(...v) - Math.min(...v); };
  assert(contrast(run(x, "auto", { intensity: 1 })[1]) > contrast(run(x, "auto", { intensity: 0 })[1]) + 40, "intensity");
  const [m, outs] = run(x, "auto", { palette: "cool" });
  const hs = outs.slice(outs.length >> 1).filter((o) => Math.max(...o) > 60).map((o) => rgbToHsv(...o.map((v) => v / 255))[0]);
  assert(hs.every((h) => h >= 0.45 && h <= 0.83), "cool palette");
  assert.deepEqual([0, 1, 2, 3, 4].map(() => m.flashOk(100)), [true, true, true, false, false]);
}
{
  const x = Float64Array.from({ length: SR * 2 }, (_, i) => 0.5 * Math.sin((2 * Math.PI * 80 * i) / SR));
  const outs = run(x, "spectrum")[1], [r, g, b] = outs[outs.length - 1];
  assert(r > 150 && g < r / 3 && b < r / 3, `spectrum ${outs[outs.length - 1]}`);
}
{ // visualizer: hue follows the notes, brightness follows every hit
  const tone = (fq) => Float64Array.from({ length: SR * 5 }, (_, i) => 0.3 * Math.sin((2 * Math.PI * fq * i) / SR));
  const hue = (fq) => { const o = run(tone(fq), "visualizer")[1]; return rgbToHsv(...o[o.length - 1].map((v) => v / 255))[0]; };
  const dist = (a, b) => Math.abs(((a - b + 1.5) % 1) - 0.5);
  assert(dist(hue(220), hue(311.1)) > 0.4, "tritone = opposite hues");
  assert(dist(hue(220), hue(330)) < 0.15, "fifth = neighbouring hues");
  { // within a song, a chord change (A -> E) is a clear colour change: spread x3 around the key
    const ch = Float64Array.from({ length: SR * 11 }, (_, i) => 0.3 * Math.sin(2 * Math.PI * (i < SR * 8 ? 220 : 330) * i / SR));
    const o = run(ch, "visualizer")[1], h = (c) => rgbToHsv(...c.map((v) => v / 255))[0];
    const d = dist(h(o[Math.trunc(SR * 8 / HOP) - 1]), h(o[o.length - 1]));
    assert(d > 0.18, `chord change spread ${d}`);
  }
  const [x] = kit(6, 1, 120), o = run(x, "visualizer")[1].slice(Math.trunc(x.length / HOP / 2)).map((c) => Math.max(...c));
  assert(Math.max(...o) - Math.min(...o) > 120, "visualizer contrast");
  { // piano, no drums: still pops on its own note attacks (threshold adapts per song)
    const xs = new Float64Array(SR * 12);
    let at = 0, k = 0, seed = 3;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
    while (true) {
      at += [0.25, 0.5, 0.75][Math.floor(rnd() * 3)];
      const i0 = Math.floor(at * SR);
      if (i0 >= xs.length) break;
      const amp = 0.1 + 0.2 * rnd(), f0 = 220 * 2 ** (((k++ * 5) % 15) / 12);
      for (let i = 0; i < SR && i0 + i < xs.length; i++) {
        const u = i / SR;
        let v = 0;
        for (let j = 1; j < 6; j++) v += Math.sin(2 * Math.PI * f0 * j * u) / j;
        xs[i0 + i] += amp * Math.exp(-u / 0.5) * v;
      }
    }
    const m = new MusicSync({ ...DEFAULTS, music_style: "visualizer" });
    let pops = 0;
    for (let i = 0; i + HOP <= xs.length - HOP; i += HOP) {
      const t0 = m.vhit;
      m.step(xs.subarray(i, i + HOP), (i + HOP) / SR);
      if (m.vhit !== t0 && i > 4 * SR) pops++;
    }
    assert(pops / 8 > 1 && pops / 8 <= 3, `piano pops ${pops / 8}`);
  }
  assert(Math.max(...run(new Float64Array(SR * 2), "visualizer")[1].map((c) => Math.max(...c))) <= Math.round(DEFAULTS.min_bright * 255) + 1, "visualizer silence");
}
assert.deepEqual(avMix([0, 0, 255], 1, 0.05, 0.7), [0, 0, 255]);
assert.deepEqual(avMix([0, 0, 255], 0, 0.05, 1), [0, 0, 13]);
assert.deepEqual(avMix([0, 0, 13], 1, 0.05, 0.7), [0, 0, 77]); // Python rounds half to even: 76
assert.deepEqual(avMix([40, 20, 0], 0, 0.1, 0.7), [26, 13, 0]);
assert.deepEqual(avMix([0, 0, 0], 0, 0.1, 0.7), [26, 26, 26]);
const f = new Fade({ ...DEFAULTS, speed: 6 });
f.step(0);
assert.deepEqual(f.step(5), [0, 255, 255]); // speed 6 = 10 s cycle: half way = cyan
console.log("ok");
