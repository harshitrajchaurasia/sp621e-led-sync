// Collects mono 512-sample hops for MusicSync (same hop as the desktop app) and posts them to the page.
// Runs on the audio thread, so it keeps going while the tab is in the background.
class Hops extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(512); this.n = 0; }
  process(inputs) {
    const ch = inputs[0];
    if (ch && ch.length) {
      for (let i = 0; i < ch[0].length; i++) {
        let s = 0;
        for (const c of ch) s += c[i];
        this.buf[this.n++] = s / ch.length;
        if (this.n === 512) { this.port.postMessage(this.buf); this.buf = new Float32Array(512); this.n = 0; }
      }
    }
    return true;
  }
}
registerProcessor("hops", Hops);
