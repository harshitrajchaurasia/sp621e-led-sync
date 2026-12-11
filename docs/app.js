// Web version of the desktop app: Web Bluetooth -> SP621E, screen capture + audio in the browser.
import { DEFAULTS, ScreenSync, MusicSync, Fade, avMix, follow } from "./sync.js";

const SERVICE = 0xffe0, CHAR = 0xffe1;
const POWER = 0x62, EFFECT = 0x63, BRIGHT = 0x66, SPEED = 0x67, LENGTH = 0x68, COLOR = 0x69, SOLID = 0xbe;
const RAINBOW = 0x8e, RAINBOW_SPEED = 2;
const pkt = (cmd, ...data) => new Uint8Array([0xa0, cmd, data.length, ...data]);
const color = (r, g, b, level) => pkt(COLOR, r, g, b, level);
const $ = (id) => document.getElementById(id);

function effectNames() { // controller effects 0x01..0x8E (same order as the desktop app / uniled)
  const c = ["Red", "Green", "Blue", "Yellow", "Cyan", "Purple", "White"];
  const pairs = c.flatMap((a, i) => c.slice(i + 1).map((b) => `${a}/${b}`));
  const n = ["Rainbow", "Rainbow Meteor", "Rainbow Stars", "Rainbow Spin",
    ...["Red/Yellow", "Red/Purple", "Green/Yellow", "Green/Cyan", "Blue/Purple", "Blue/Cyan"].map((x) => `Fire ${x}`),
    ...c.map((x) => `Comet ${x}`), ...c.map((x) => `Meteor ${x}`), ...pairs.map((p) => `Gradual Snake ${p}`),
    ...c.map((x) => `Wave ${x}`), ...pairs.map((p) => `Wave ${p}`), ...c.map((x) => `Stars ${x}`),
    ...c.slice(0, 6).map((x) => `Background Stars ${x}`),
    ...c.map((x) => `Background Stars ${x === "White" ? x : x + "/White"}`),
    ...c.map((x) => `Breath ${x}`), ...c.map((x) => `Stacking ${x}`),
    "Stack Full Colour", ...c.slice(0, -1).map((x, i) => `Stack ${x}/${c[i + 1]}`),
    "Snake Red/Blue/White", "Snake Green/Yellow/White", "Snake Red/Green/White", "Snake Red/Yellow", "Snake Red/White",
    "Snake Green/White", ...c.map((x) => `Comet Spin ${x}`), ...c.map((x) => `Dot Spin ${x}`),
    ...c.map((x) => `Segment Spin ${x}`), "Gradient"];
  return [[SOLID, "Solid colour"], ...n.map((name, i) => [i + 1, name])];
}

// ---- settings (localStorage), same keys as the desktop app
const saved = JSON.parse(localStorage.getItem("beaminglyt") || "{}");
const cfg = { ...DEFAULTS, ...(saved.sync || {}) };
const st = { level: saved.level ?? 255, mode: saved.mode ?? "manual", effect: saved.effect ?? RAINBOW, rgb: saved.rgb ?? [255, 255, 255] };
const save = () => localStorage.setItem("beaminglyt", JSON.stringify({ ...st, sync: cfg }));

// ---- timers in a worker: page timers are throttled to once a second (or worse) in background tabs
const timer = new Worker(URL.createObjectURL(new Blob([`
  const iv = {};
  onmessage = ({data: [op, id, ms]}) => {
    if (op === "sleep") setTimeout(() => postMessage(id), ms);
    else if (op === "every") iv[id] = setInterval(() => postMessage(id), ms);
    else { clearInterval(iv[id]); delete iv[id]; }
  };`], { type: "text/javascript" })));
const waiting = new Map();
let timerId = 0;
timer.onmessage = ({ data }) => waiting.get(data)?.();
const sleep = (ms) => new Promise((ok) => { const id = ++timerId; waiting.set(id, () => { waiting.delete(id); ok(); }); timer.postMessage(["sleep", id, ms]); });
const every = (ms, fn) => { const id = ++timerId; waiting.set(id, fn); timer.postMessage(["every", id, ms]); return () => { waiting.delete(id); timer.postMessage(["stop", id]); }; };

// ---- strip: newest packet per command, paced writes (unpaced no-response writes build a backlog)
const strip = {
  device: null, char: null, pending: new Map(), busy: false, sent: 0, wanted: false,
  async choose(all) {
    this.device = await navigator.bluetooth.requestDevice(all
      ? { acceptAllDevices: true, optionalServices: [SERVICE] }
      : { filters: [{ namePrefix: "SP6" }, { namePrefix: "BeamingLYT" }], optionalServices: [SERVICE] });
    this.device.addEventListener("gattserverdisconnected", () => this.reconnect());
    this.wanted = true;
    await this.open();
  },
  async open() {
    status(`Connecting to ${this.device.name || "strip"}…`);
    const server = await this.device.gatt.connect();
    this.char = await (await server.getPrimaryService(SERVICE)).getCharacteristic(CHAR);
    status(`Connected to ${this.device.name || "strip"}`, true);
    onConnected();
    this.pump();
  },
  async reconnect() {
    this.char = null;
    while (this.wanted && !this.char) {
      status("Strip disconnected. Reconnecting…");
      try { await this.open(); } catch { await sleep(2000); }
    }
  },
  disconnect() { this.wanted = false; this.device?.gatt.disconnect(); this.char = null; status("Disconnected"); },
  send(p) { this.pending.delete(p[1]); this.pending.set(p[1], p); this.pump(); },
  async pump() {
    if (this.busy || !this.char) return;
    this.busy = true;
    try {
      while (this.pending.size && this.char) {
        const [cmd, p] = this.pending.entries().next().value;
        this.pending.delete(cmd);
        if (cmd === COLOR && this.char.properties.writeWithoutResponse && ++this.sent % 8) {
          await this.char.writeValueWithoutResponse(p);
          await sleep(25);
        } else await this.char.writeValueWithResponse(p); // every 8th colour confirmed: bounds any backlog
      }
    } catch (e) { console.warn("write", e); } finally { this.busy = false; }
  },
};

// ---- live preview: the page glow is the colour sent to the strip
function show(rgb) { document.documentElement.style.setProperty("--led", `rgb(${rgb.join(",")})`); }
const sendColor = (rgb) => { show(rgb); strip.send(color(...rgb, st.level)); };

// ---- capture
async function captureScreen(withAudio) {
  const stream = await navigator.mediaDevices.getDisplayMedia({
    video: { frameRate: 30 }, audio: withAudio ? { echoCancellation: false, noiseSuppression: false, autoGainControl: false } : false,
    systemAudio: "include", selfBrowserSurface: "exclude", surfaceSwitching: "include",
  });
  return stream;
}

function frameReader(track) { // latest downsampled frame (~160 px wide, like the app's 12x stride)
  const s = track.getSettings(), w = 160, h = Math.max(1, Math.round((160 * (s.height || 9)) / (s.width || 16)));
  const canvas = new OffscreenCanvas(w, h), ctx = canvas.getContext("2d", { willReadFrequently: true });
  const r = { latest: null, stop: () => {} };
  if ("MediaStreamTrackProcessor" in window) { // keeps delivering frames while the tab is hidden
    const reader = new MediaStreamTrackProcessor({ track }).readable.getReader();
    let on = true;
    (async () => {
      while (on) {
        const { value, done } = await reader.read();
        if (done) break;
        ctx.drawImage(value, 0, 0, w, h); value.close();
        r.latest = ctx.getImageData(0, 0, w, h);
      }
    })();
    r.stop = () => { on = false; reader.cancel(); };
  } else {
    const v = Object.assign(document.createElement("video"), { srcObject: new MediaStream([track]), muted: true });
    v.play();
    r.stop = every(33, () => { if (v.readyState >= 2) { ctx.drawImage(v, 0, 0, w, h); r.latest = ctx.getImageData(0, 0, w, h); } });
  }
  return r;
}

async function audioHops(stream, onHop) {
  const ctx = new AudioContext({ sampleRate: 48000, latencyHint: "interactive" });
  await ctx.audioWorklet.addModule("hop-worklet.js");
  const src = ctx.createMediaStreamSource(stream), node = new AudioWorkletNode(ctx, "hops"), mute = ctx.createGain();
  mute.gain.value = 0;
  src.connect(node).connect(mute).connect(ctx.destination); // must reach the output to keep running
  let hops = 0;
  node.port.onmessage = ({ data }) => onHop(data, (++hops * 512) / 48000);
  await ctx.resume();
  return () => ctx.close();
}

async function audioStream(display) {
  if ($("audio-src").value === "mic") {
    return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
  }
  const s = display || (await captureScreen(true));
  if (!s.getAudioTracks().length) {
    s.getTracks().forEach((t) => t.stop());
    throw new Error("No audio was shared. Share a tab or your entire screen with “Share audio” turned on, or switch Audio to Microphone.");
  }
  return s;
}

// ---- modes
let stopMode = () => {};
const streams = [];
const stopAll = () => { stopMode(); stopMode = () => {}; streams.splice(0).forEach((s) => s.getTracks().forEach((t) => t.stop())); };

async function setMode(m) {
  stopAll();
  st.mode = m; save();
  document.querySelectorAll("[name=mode]").forEach((r) => (r.checked = r.value === m));
  note("");
  if (m === "manual") {
    strip.send(pkt(EFFECT, st.effect));
    if (st.effect === SOLID) sendColor(st.rgb);
    else show([90, 90, 90]);
    return;
  }
  strip.send(pkt(EFFECT, SOLID));
  try {
    if (m === "fade") {
      const f = new Fade(cfg), t0 = performance.now();
      stopMode = every(25, () => sendColor(f.step((performance.now() - t0) / 1000)));
    } else if (m === "screen") {
      const s = await captureScreen(false); streams.push(s);
      const fr = frameReader(s.getVideoTracks()[0]), ss = new ScreenSync(cfg), t0 = performance.now();
      const tick = every(16, () => { sendColor(ss.step(fr.latest, (performance.now() - t0) / 1000)); fr.latest = null; });
      stopMode = () => { tick(); fr.stop(); };
      s.getVideoTracks()[0].onended = () => setMode("manual");
    } else { // music / av
      const display = m === "av" ? await captureScreen($("audio-src").value !== "mic") : null;
      if (display) streams.push(display);
      const a = await audioStream(display); if (a !== display) streams.push(a);
      const ms = new MusicSync(cfg), ss = m === "av" ? new ScreenSync(cfg) : null;
      const fr = display ? frameReader(display.getVideoTracks()[0]) : null;
      let env = 0;
      const close = await audioHops(a, (hop, now) => {
        let rgb = ms.step(hop, now);
        if (ss) {
          env = follow(env, ms.level, 512 / 48000);
          rgb = avMix(ss.step(fr.latest, now), env, cfg.min_bright, cfg.intensity); fr.latest = null;
        }
        sendColor(rgb);
      });
      stopMode = () => { close(); fr?.stop(); };
      (display || a).getTracks()[0].onended = () => setMode("manual");
    }
  } catch (e) {
    note(e.name === "NotAllowedError" ? "Sharing was cancelled. Pick the mode again to share your screen or audio." : e.message);
    st.mode = "manual"; save();
    document.querySelector("[name=mode][value=manual]").checked = true;
  }
}

// ---- UI
const status = (text, ok = false) => { $("status").textContent = text; document.body.classList.toggle("connected", ok); };
const note = (text) => { $("note").textContent = text; $("note").hidden = !text; };

function onConnected() {
  strip.send(pkt(POWER, 1));
  strip.send(pkt(BRIGHT, st.level));
  strip.send(pkt(SPEED, cfg.speed));
  strip.send(pkt(LENGTH, cfg.length));
  if (st.mode === "manual" || st.mode === "fade") setMode(st.mode);
  else note("Pick a sync mode to share your screen or audio.");
}

function range(id, key, cast, onInput) {
  const el = $(id), out = el.nextElementSibling;
  const set = (v) => { el.value = v; if (out) out.textContent = (+v).toFixed(+el.step && +el.step < 1 ? 2 : 0); };
  set(key in cfg ? cfg[key] : st[key]);
  el.addEventListener("input", () => { set(el.value); onInput(cast(el.value)); save(); });
  return set;
}

function init() {
  if (!navigator.bluetooth) {
    $("unsupported").hidden = false;
    $("connect").disabled = true;
  }
  $("connect").onclick = async () => {
    try { await strip.choose($("all-devices").checked); } catch (e) {
      status(e.name === "NotFoundError" ? "No strip chosen. Close the phone app, then press Connect and pick your strip." : `Couldn't connect: ${e.message}`);
    }
  };
  $("disconnect").onclick = () => { stopAll(); strip.disconnect(); };
  $("on").onclick = () => strip.send(pkt(POWER, 1));
  $("off").onclick = () => strip.send(pkt(POWER, 0));

  const eff = $("effect");
  for (const [id, name] of effectNames()) eff.add(new Option(name, id));
  eff.value = st.effect;
  eff.onchange = () => { st.effect = +eff.value; setMode("manual"); };
  $("rainbow").onclick = () => { setSpeed(RAINBOW_SPEED); cfg.speed = RAINBOW_SPEED; strip.send(pkt(SPEED, RAINBOW_SPEED)); st.effect = RAINBOW; eff.value = RAINBOW; setMode("manual"); };
  const pick = $("colour");
  pick.value = "#" + st.rgb.map((v) => v.toString(16).padStart(2, "0")).join("");
  pick.oninput = () => {
    st.rgb = [1, 3, 5].map((i) => parseInt(pick.value.slice(i, i + 2), 16));
    st.effect = SOLID; eff.value = SOLID;
    if (st.mode !== "manual") setMode("manual"); else { strip.send(pkt(EFFECT, SOLID)); sendColor(st.rgb); save(); }
  };

  range("level", "level", Number, (v) => { st.level = v; strip.send(pkt(BRIGHT, v)); });
  const setSpeed = range("speed", "speed", Number, (v) => { cfg.speed = v; strip.send(pkt(SPEED, v)); });
  range("length", "length", Number, (v) => { cfg.length = v; strip.send(pkt(LENGTH, v)); });

  document.querySelectorAll("[name=mode]").forEach((r) => (r.onchange = () => setMode(r.value)));
  document.querySelector(`[name=mode][value=${st.mode}]`).checked = true;

  const tuners = {};
  for (const [id, key] of [["smooth", "smooth_ms"], ["sat", "saturation"], ["boost", "boost"], ["glow", "min_bright"],
    ["sens", "sensitivity"], ["offset", "offset_ms"], ["intensity", "intensity"]]) {
    tuners[key] = range(id, key, Number, (v) => (cfg[key] = v));
  }
  for (const [id, key] of [["screen-style", "screen_style"], ["music-style", "music_style"], ["palette", "palette"]]) {
    const el = $(id);
    el.value = cfg[key];
    el.onchange = () => { cfg[key] = el.value; save(); };
    tuners[key] = (v) => (el.value = v);
  }
  document.querySelectorAll("[data-preset]").forEach((b) => (b.onclick = () => {
    const [ms, sat] = b.dataset.preset.split(",").map(Number);
    Object.assign(cfg, { smooth_ms: ms, saturation: sat }); tuners.smooth_ms(ms); tuners.saturation(sat); save();
  }));
  $("reset").onclick = () => {
    for (const k in tuners) if (k !== "speed") { cfg[k] = DEFAULTS[k]; tuners[k](DEFAULTS[k]); }
    save();
  };
  status("Not connected");
}

init();
