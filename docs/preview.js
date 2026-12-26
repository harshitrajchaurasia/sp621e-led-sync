// "No strip?" preview: the real ScreenSync engine on a picture, plus the 7-byte colour frame it would send.
import { DEFAULTS, ScreenSync } from "./sync.js";

const $ = (id) => document.getElementById(id), calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const cv = $("pv"), g = cv.getContext("2d"), small = new OffscreenCanvas(160, 90), sg = small.getContext("2d", { willReadFrequently: true });
const hex = (rgb) => rgb.map((v) => v.toString(16).padStart(2, "0").toUpperCase()).join(" ");
const frame = (rgb) => "A0 69 04 " + hex(rgb) + " FF";

// sample screens, drawn here so there are no pictures to license
const scenes = {
  film() { // a sunset in letterbox: the black bars must not darken the light
    const sky = g.createLinearGradient(0, 48, 0, 250); sky.addColorStop(0, "#3b1d5e"); sky.addColorStop(.55, "#e0533a"); sky.addColorStop(1, "#ffb347");
    g.fillStyle = "#000"; g.fillRect(0, 0, 640, 360); g.fillStyle = sky; g.fillRect(0, 48, 640, 202);
    g.fillStyle = "#ffd77a"; g.beginPath(); g.arc(420, 238, 46, Math.PI, 0); g.fill();
    const sea = g.createLinearGradient(0, 250, 0, 312); sea.addColorStop(0, "#7a2f3b"); sea.addColorStop(1, "#1b1230"); g.fillStyle = sea; g.fillRect(0, 250, 640, 62);
    g.fillStyle = "#15091f"; g.beginPath(); g.moveTo(0, 312); g.lineTo(0, 232); g.lineTo(90, 210); g.lineTo(170, 252); g.lineTo(170, 312); g.fill();
  },
  game() { // sky and field, plus a small bright HUD that should not win
    const sky = g.createLinearGradient(0, 0, 0, 170); sky.addColorStop(0, "#4aa3ff"); sky.addColorStop(1, "#bfe3ff"); g.fillStyle = sky; g.fillRect(0, 0, 640, 170);
    g.fillStyle = "#3f9b3a"; g.fillRect(0, 170, 640, 190); g.fillStyle = "#2f7d2c";
    for (let i = 0; i < 14; i++) { g.beginPath(); g.ellipse(i * 50 + 10, 175, 40, 14, 0, 0, Math.PI * 2); g.fill(); }
    g.fillStyle = "#6b4a2b"; g.fillRect(300, 200, 18, 70); g.fillStyle = "#256b22"; g.beginPath(); g.arc(309, 192, 40, 0, Math.PI * 2); g.fill();
    g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(18, 18, 170, 26); g.fillStyle = "#ff2b3d"; g.fillRect(22, 22, 120, 18); // health
    g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(540, 18, 82, 82); g.fillStyle = "#ffe14d"; g.fillRect(577, 55, 8, 8); // map
    g.fillStyle = "#fff"; g.font = "bold 22px system-ui"; g.fillText("x 24", 560, 336);
  },
  city() { // dark blue with pink neon: the average is a purple that is not on screen
    g.fillStyle = "#070a1a"; g.fillRect(0, 0, 640, 360);
    [[20, 150, 90], [120, 100, 70], [200, 170, 110], [320, 80, 80], [410, 130, 100], [520, 60, 120]].forEach(([x, y, w]) => { g.fillStyle = "#111833"; g.fillRect(x, y, w, 360 - y); });
    g.fillStyle = "#ff2fa8"; g.fillRect(140, 130, 40, 120); g.fillStyle = "#19e3ff"; g.fillRect(430, 160, 60, 16); g.fillRect(430, 190, 60, 16);
    g.fillStyle = "#ffcf3a"; for (let i = 0; i < 40; i++) g.fillRect(30 + ((i * 97) % 580), 120 + ((i * 53) % 200), 6, 8);
  },
};

let run = 0;
function show() {
  sg.drawImage(cv, 0, 0, 160, 90); const img = sg.getImageData(0, 0, 160, 90), me = ++run;
  const vib = new ScreenSync({ ...DEFAULTS }), avg = new ScreenSync({ ...DEFAULTS, screen_style: "average" });
  const t0 = performance.now(), paint = (now) => {
    if (me !== run) return;
    const first = now === t0, v = vib.step(first ? img : null, now / 1000), a = avg.step(first ? img : null, now / 1000); // the engine counts seconds
    $("pv-mon").style.setProperty("--led", `rgb(${v})`); $("sw-v").style.background = `rgb(${v})`; $("sw-a").style.background = `rgb(${a})`;
    $("hex-v").textContent = "#" + hex(v).replace(/ /g, ""); $("hex-a").textContent = "#" + hex(a).replace(/ /g, ""); $("bytes").textContent = frame(v);
    if (now - t0 < 1200) requestAnimationFrame(paint);
  };
  paint(t0); if (calm) { run++; const v = vib.step(null, t0 / 1000 + 5), a = avg.step(null, t0 / 1000 + 5); $("pv-mon").style.setProperty("--led", `rgb(${v})`); $("sw-v").style.background = `rgb(${v})`; $("sw-a").style.background = `rgb(${a})`; $("hex-v").textContent = "#" + hex(v).replace(/ /g, ""); $("hex-a").textContent = "#" + hex(a).replace(/ /g, ""); $("bytes").textContent = frame(v); }
}
const buttons = document.querySelectorAll("[data-scene]");
function scene(name) { buttons.forEach((b) => b.setAttribute("aria-pressed", b.dataset.scene === name)); scenes[name](); show(); }
buttons.forEach((b) => b.addEventListener("click", () => scene(b.dataset.scene)));
$("pv-file").addEventListener("change", async (e) => {
  const f = e.target.files[0]; if (!f) return;
  try {
    const bmp = await createImageBitmap(f), k = Math.max(640 / bmp.width, 360 / bmp.height); // cover the screen, like a film would
    g.fillStyle = "#000"; g.fillRect(0, 0, 640, 360); g.drawImage(bmp, (640 - bmp.width * k) / 2, (360 - bmp.height * k) / 2, bmp.width * k, bmp.height * k);
    buttons.forEach((b) => b.setAttribute("aria-pressed", "false")); show();
  } catch { $("pv-file").value = ""; }
});
scene("film");

// colour frame maker
const mk = $("mk"), out = $("mk-out"), make = () => { const n = parseInt(mk.value.slice(1), 16); out.textContent = frame([n >> 16, (n >> 8) & 255, n & 255]); };
mk.addEventListener("input", make); make();
$("mk-copy").addEventListener("click", async (e) => { try { await navigator.clipboard.writeText(out.textContent); e.target.textContent = "Copied"; } catch { getSelection().selectAllChildren(out); e.target.textContent = "Selected"; } setTimeout(() => (e.target.textContent = "Copy"), 1500); });

// story parts rise in as they scroll into view
document.documentElement.classList.add("js");
const seen = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); seen.unobserve(e.target); } }), { threshold: 0.2 });
document.querySelectorAll(".story section").forEach((s) => seen.observe(s));
