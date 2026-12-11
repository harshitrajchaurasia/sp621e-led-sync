# Music sync: research, measurements, design decisions

Why `sync.MusicSync` (style `auto`) and `app.Strip` work the way they do. Read before changing either.

## 1. Hardware limits (measured on a real strip, 2026-12-11)

- SP621E takes one colour for the whole strip. There is no per-LED command, so spatial effects (bass in the centre, scrolling spectrum, instruments in zones) are impossible on this controller.
- BLE throughput is the bottleneck. Measured with bench scripts that write to `ffe1` and time the writes. A with-response write sent after a burst of no-response writes measures how fast the burst actually drained.

| Link state | With response | Without response |
|---|---|---|
| First seconds after connect | ~22/s, 45 ms | bursts drain ~32-59/s |
| After Windows relaxes the interval (default, steady state) | 8.9/s, 120 ms | ~15/s sustainable; faster = backlog |
| `fast_link()` = `BluetoothLEPreferredConnectionParameters.ThroughputOptimized` | ~20-22/s, 45 ms | 46/s paced, confirmed writes still 43 ms median / 52 ms p90 = no queue |

- The original bug ("music/screen sync don't work"): the app sent ~60 no-response colours/s. Windows queued them, so the lights lagged seconds behind the music. Effect writes then failed with `BleakError ... Unreachable` (seen in the app log). Beat detection itself was working.
- Current strip loop:
  - colours: no response, `asyncio.sleep(0.02)` pacing, every 8th colour confirmed (bounds any backlog);
  - other commands: confirmed;
  - `send()` coalesces, so the newest colour always goes next.
- `fast_link()` uses the private `client._backend._requester` (bleak 3.1.0 WinRT backend). It needs Windows 11, and the returned handle must stay referenced for the connection's lifetime.
- Not yet known: whether the controller renders every colour instantly or fades internally. Needs eyes on the strip.

## 2. What the research says

### Algorithms
- **Beat tracking** (BTrack; Davies & Plumbley ISMIR 2004 "Causal Tempo Tracking of Audio"; IBT ISMIR 2010; michaelkrzyzaniak Beat-and-Tempo-Tracking):
  - onset-strength function -> autocorrelation / comb filter -> tempo;
  - comb over recent onsets -> phase;
  - predict the next beat.
  - Prediction keeps the pulse steady through fills and lets beats fire early to cancel latency.
- **Onset detection: SuperFlux** (Böck & Widmer, DAFx 2013): log-filtered spectrogram, positive difference against a frequency-max-filtered previous frame. Up to 60 % fewer false positives on vibrato. Causal, so it works in real time.
- **Scott Lawson, audio-reactive-led-strip** ("Audio reactive LED strips are diabolically hard"):
  - 24 mel bands, 200 Hz-12 kHz, 60 fps;
  - ExpFilter gain (rise 0.99 / decay 0.01) and smoothing (rise 0.99 / decay 0.5);
  - "pixel poverty": every pixel must carry a perceptually meaningful feature;
  - beat detection called unsolved; brightness perception is non-linear (gamma).
- **WLED sound-reactive**:
  - set squelch first, then AGC presets (normal/vivid/lazy);
  - its "peak detection is NOT beat detection" (it is loudness above average plus a threshold).
- **Drum classification by band only cross-triggers.** Measured here: separate kick/snare/hat band detectors on a synthetic kit counted 11 kicks for 6, so that approach was dropped. Research uses spectral templates / NMF or classifiers instead.
- **Structure** (DJ cue-point paper arXiv 2007.08411; Lightjams; Time-line; Conductør; open-source EDM engines):
  - a drop is mostly the kick returning after an absence, with an energy jump;
  - change looks on bar or phrase boundaries, confirmed over bars;
  - builds are inferred from rising energy while the kick is absent.

### Perception and safety
- **Audio-visual sync tolerance** (PMC4451240; Eg & Behne 2015 Frontiers):
  - undetected roughly from 75 ms audio-leading to 188 ms audio-lagging for impact events;
  - people notice lights that *lead* the sound sooner than lights that trail it.
  - Our path: audio is captured before the speaker's output buffer, plus BLE ~20-45 ms. Net is roughly neutral. Bluetooth speakers make the lights lead, hence the `offset_ms` knob.
- **Colour** (Whiteford et al. 2018 "Color, Music, and Emotion"; Isbilen; Spence 2020):
  - music-colour matches are mediated by emotion (arousal, valence);
  - high arousal goes with warm/saturated colours (red/yellow), calm with blue;
  - faster major-key music goes with lighter, yellower colours.
- **Flashes:** at most 3 per second (photosensitivity guideline; ardakarayel/music-reactive-led caps hard transitions at 3/s).

### Successful products
- **Philips Hue Sync / Hue app music mode:**
  - beat detection ("1:1 with the rhythm") and frequency mapping (high vs low notes get different colours);
  - one **Intensity** control: subtle = lights shift slowly between colours, high = pulse and flash rapidly;
  - palette choice or auto. The Spotify integration uses pre-analysed song metadata (sections, segments, loudness, pitch), which is impossible live.
- **Nanoleaf:**
  - Rhythm (room mic) reacts to sound, beat, frequency or volume, depending on the scene; "Beat Drop" is more explosive on bass-heavy genres.
  - **Orchestrator** (desktop app, computer audio like ours) follows beats, melody and spectrum. Energetic songs pulse, slow melodic songs get gentle animation. Palettes are customisable.
- **Govee music modes:** Energetic = flashes and colour changes on beats; Rhythm = smoother transitions; Spectrum = bass red / treble blue; Rolling = colours sweep along the strip.
- **LedFx** (source read, `ledfx/effects/audio.py`, `melbank.py`, effects):
  - 30 kHz resample, FFT 4096, hop 500 (60 fps);
  - 3 melbanks (to 350 / 2000 / 15000 Hz, 24 bands each);
  - aubio `onset("hfc")`, aubio `tempo` for beats, `bar_oscillator` counting beats mod 4;
  - lows = 0-250 Hz with ExpFilter (decay 0.2, rise 0.97);
  - volume gate `min_volume` 0.2, `delay_ms` setting;
  - Power effect: bass fill + white sparks on onset; Strobe/Bar: tempo-phase driven.
- **KeyboardVisualizer (OpenRGB):** single-colour mode = brightness from one low FFT bin (bass) times the chosen colour. Defaults: decay 80 %/update, avg 8, normalisation offset 0.04 / scale 0.5.
- **SignalRGB:** exposes `engine.audio.level` (-100..0 dB) to scripts and notes frequency data needs normalising.

### FOSS music visualizers (read 2026-12-12)
- **projectM / MilkDrop** (`Audio/Loudness.cpp`): bass/mid/treb = summed spectrum slices divided by that band's own long average (~4 s; 0.992/frame at 30 fps), so 1.0 = usual level for that band. `_att` = fast follower (attack 0.2 / release 0.5 per 30 fps frame). Every band is on its own scale, so hats and vocals move the picture as much as the kick.
- **cava** (`cavacore.c`): log-spaced bars, separate longer FFT for bass, f^0.85 EQ; autosens drops gain 2 %/frame on overshoot and raises it 0.1 %/frame otherwise; gravity fall-off holds the peak then falls quadratically (`peak*(1 - fall^2*2/noise_reduction)`, `fall += 0.028`/frame at 66 fps), plus an integral smoother.
- **WLED sound-reactive** (`FX.cpp` Freqwave / Freqmatrix): hue = dominant FFT peak frequency mapped linearly (80 Hz .. upper limit), brightness = smoothed volume x sensitivity, saturation 240.

## 3. Design decisions in `MusicSync` `auto` (maps to the research)

| Feature | Source idea |
|---|---|
| `Tempo`: smoothed SuperFlux onset strength, 6 s autocorrelation + 2x comb x log-Gaussian prior (120 BPM, 0.8 oct), 60-190 BPM, 4-beat comb phase, predicted beats | BTrack / Davies-Plumbley / Ellis prior |
| Smoothing onset strength before autocorrelation (`[.1 .2 .4 .2 .1]`) | fixes the 150 BPM -> 75 octave error (37.5-frame period vs 1-frame spikes) |
| `Onset` gate: within 15 dB of the recent peak | stops noise "kicks" during breakdowns |
| Pulse on beat, decay 0.3 beat | Hue / Govee Energetic |
| Bass transient (energy[0] minus 1 s mean) drives brightness | KeyboardVisualizer / LedFx Magnitude: reacts before tempo lock |
| Arousal = loudness vs 30 s peak + onset density + tempo -> calm / groove / hype palettes | Whiteford 2018; Nanoleaf Orchestrator |
| Colour steps on downbeats (2 bars / 1 bar / 2 beats) | DJ / lighting practice: change on bar boundaries |
| White accents on off-beat hits | LedFx Power sparks |
| Breakdown breathing, drop flash when the kick returns | Lightjams / Conductør / EDM engines |
| `intensity` 0..1 | Hue intensity levels |
| `palette` auto / party / warm / cool / neon | Hue / Nanoleaf palettes |
| Max 3 flashes/s, v**2 gamma | safety guideline; Lawson gamma |
| `offset_ms` (negative = predicted beats early, positive = delay line) | LedFx `delay_ms`; AV-sync research |

`visualizer` style (default since 2026-12-12, user: "music sync is a music visualizer, it reacts to everything"):
- hue = notes playing: power-weighted pitch class of 130 Hz-4 kHz bins from an own 8192-sample window (5.9 Hz bins; the 2048 window blurs semitones below ~400 Hz, test caught it), placed on the circle of fifths (fifth = neighbouring colour, tritone = opposite), 120 ms glide. Chroma instead of WLED's dominant peak: octave-invariant, so a chord keeps its colour whatever octave plays it.
- brightness = 0.15 + 0.85 x MilkDrop band drive (bass/mid/treble each vs own 4 s average, weights 0.45/0.35/0.2) with cava gravity fall, + all-band onset spark (x intensity).
- Pop (user 2026-12-12: "colors should pop and react"): first version (hue glide 0.12 s, no gamma) swung round the wheel several times a second at ~80 % brightness and looked like random flicker. Now: chord colour = 0.25 s chroma average; a hit (kick, strong snare/clap) or tracked beat flashes (max 3/s) and snaps the colour to the chord within ~30 ms; between hits colour holds (1.5 s drift) and brightness breathes (v**2). 45 s 160 BPM song: 2.5 pops/s, brightness p10/p50/p90 0.09/0.26/0.66.
- Per-song pops (user: "every song is different, make it pop for every song"): pop when onset strength / its 1 s average (average floored at 0.05) exceeds an adaptive threshold: x1.15 per pop, sinks over 3.5 s, floor 3 (cava-autosens idea applied to events). Tracked beats also pop (catch buried drums). Pops/s after 5 s: drums 1.6, piano without drums 1.7, rock with buried kick 1.5 (beats), two real songs 2.2-2.5, attack-free pad 0.9. Floor 1.8 made the pad pop 2/s on beating/wobble; an absolute strength floor can't separate pad (p99 0.30) from buried-kick rock (p99 0.14).
- Capture is already real time: WASAPI loopback, 512-sample hops (10.7 ms), 94 updates/s measured live, 0.2 ms analysis.
- Chords relative to the key. A song stays in one key, so raw chroma hue stayed in one colour family: a second-by-second comparison of a live song against the LED output showed red/pink/magenta 69 % of the time, which felt like "just a gradient". Key = 20 s chroma average; each chord's angle from the key is multiplied by 3 (clipped to ±180°), so I / IV / V chords are 90° apart instead of 30°. On three recordings, time inside one 90° colour family fell from 53–69 % to 33–50 %, and colour changes larger than 60° rose from 18–30 to 29–43 per minute. Brightness already flashed on about every beat (3–4 visible flashes/s), so it was left unchanged.
- Replay of a 45 s song vs `auto`: brightness correlation with loudness 0.33 -> 0.59, mids 0.08 -> 0.36, treble 0.06 -> 0.34; hue covers the wheel (auto sat on two reds). 0.17 ms/hop.

Removed styles: `pulse` and `instruments` (old saved values fall back to `auto`). Kept: `spectrum` (Govee/Hue frequency mapping) and `energy`.

## 4. ESP32 path (per-LED zones)

- An ESP32 dev board (~Rs 400-600) flashed with WLED (open source, installs from a web page) replaces the SP621E on the strip's 3 wires (5V, GND, data).
- LedFx (FOSS Windows app) then streams per-LED audio-reactive effects over Wi-Fi at ~60 fps with ~10-20 ms latency.
- This project perfects the stock SP621E controller first.

## 5. Open items

- Confirmed working with real music on the strip. Tune `offset_ms` if lights feel early/late (e.g. Bluetooth speakers).
- Strip rate is now ~45 colours/s (no sleep after the confirmed write). Music + Screen smooths the music level with an attack/release envelope (70 / 350 ms) because game audio made brightness jump; music-only mode still uses the beat pulses directly.
- Next: improve music sync further (2026-12-12); start by asking what feels wrong on real songs.
- A live analyser method exists (no BLE): loopback -> `MusicSync` -> print BPM, `tempo.conf`, beats, kicks, accents, drops, tier, CPU (0.2 ms/hop measured). Recreate it from this description if needed.

## Sources

- https://github.com/adamstark/BTrack
- https://archives.ismir.net/ismir2004/paper/000226.pdf
- https://ismir2010.ismir.net/proceedings/ismir2010-50.pdf
- https://github.com/michaelkrzyzaniak/Beat-and-Tempo-Tracking
- https://github.com/CPJKU/SuperFlux
- https://dafx.de/paper-archive/details/0oee-99Z88WL7pSo749gcA
- https://scottlawsonbc.com/post/audio-led
- https://raw.githubusercontent.com/scottlawsonbc/audio-reactive-led-strip/master/python/visualization.py
- https://kno.wled.ge/advanced/audio-reactive/
- https://github.com/atuline/WLED/wiki/Squelch-and-Gain
- https://mm.kno.wled.ge/WLEDSR/Reactive-Animations/
- https://pmc.ncbi.nlm.nih.gov/articles/PMC4451240
- https://www.frontiersin.org/articles/10.3389/fpsyg.2015.00736/full
- https://pmc.ncbi.nlm.nih.gov/articles/PMC6240980
- https://arxiv.org/pdf/2007.08411
- https://www.lightjams.com/musicToDMX.html
- https://time-line.io/usecases/dj-lighting-automation
- https://www.conductor.lighting/
- https://github.com/Frankvandetechniek/ELC-Responsive-Music03
- https://github.com/ardakarayel/music-reactive-led
- https://www.philips-hue.com/en-us/explore-hue/propositions/entertainment/sync-with-music
- https://www.signify.com/en-us/our-company/news/press-releases/2018/20180531-create-surround-sound-for-your-eyes-with-philips-hue-sync
- https://philips-hue.com/en-us/explore-hue/works-with/spotify
- https://nanoleaf.me/blogs/news/ces-2024
- https://www.techhive.com/article/583051/nanoleaf-rhythm-review.html
- https://lightenify.com/how-to-sync-govee-lights-to-music/
- https://www.dumbswitches.com/govee-immersion-setup/
- https://github.com/LedFx/LedFx
- https://github.com/CalcProgrammer1/KeyboardVisualizer
- https://docs.signalrgb.com/lightscripts/audio-visualizer
