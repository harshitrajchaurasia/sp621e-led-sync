# Screen sync + Music + Screen: research (2026-12-11)

Goal: perfect `screen` and `av` modes on the current SP621E (whole strip = one colour, ~46 colour writes/s).
Music sync is done (see `music-sync-research.md`).

## 1. Ambit (commercial ambient-light app for USB per-LED backlights)

Studied for ideas on how a shipping product picks a screen colour. No Ambit code or binaries are included here.

### Screen capture
- DXGI Desktop Duplication with a GDI fallback, downscaled on the GPU before reading back.
- Same as ours in spirit (dxcam = DXGI duplication; we stride-subsample 12x on CPU).

### Colour extraction (per LED zone)
1. Zone rect. Sample centre is pushed toward the screen edge: `cx' = cx + 0.25*w*(cx - Wc)/Wc` (same for y).
2. Anchor pixel: inside a window of +/- w/5 around that centre, pick the pixel maximising
   `0.2*(1 - dist/maxdist) + 2.2*V + 1.5*S` (V = max/255, S = (max-min)/max). Brightness dominates.
3. All zone pixels -> octree colour quantiser, reduced to <= 4 colours, each with a pixel count.
4. Pick the palette colour maximising
   `score = S + 1.3*V^1.5 + 1.2*sqrt(1 - dist(colour, anchor)/441) + 2*share^0.6`
   where the S, V and anchor terms count only if `V > 0.1 and S > 0.15 and share > 0.10`
   (441 = max RGB distance). Otherwise only `2*share^0.6` counts, so grey/dark scenes give the most common colour.
   Takeaway: a colourful region must cover >10 % of the zone to win; tiny saturated specks never win; ties favour
   bright + saturated + large.
- Smoothing is applied separately, after colour extraction.

### Settings and modes
- Modes: Movie (`movieMode`), Game (`gameMode`), White, Static theme, Dynamic theme, Music, Scenes; game key/mouse effects.
- Separate settings per mode: `syncSpeed` 0.65 (movie) and `gameSyncSpeed` 0.65, `syncLightRate`/`gameSyncLightRate` 100,
  `colorSatKey` 1.0, `colorBrightnessKey` 1.0, `minBrightValue` (UI text: "While syncing with games or videos, the minimum
  background brightness independent of the screen content can be set"), `colorTransitionRate`.
- `movieScreenIndex`: user picks screen aspect (16:9 / 21:9 / 4:3) instead of automatic bar detection.
- Colour maths in linear light (we do too).
- Per-product red/green/blue rates: per-channel white balance.
- Video + music together is a flag on Movie and Game modes, with simple audio templates (exact maths not studied).
- Audio: 2048-point FFT reduced to ~20 values; music effects are simple templates (breathe, per-genre palettes).

## 2. Other products and open source

- **Philips Hue Sync** (patents US 11,856,673 and US 12,062,220, Signify):
  - Colour = mean, trimean, median, mode, dominant (histogram peak) or "feature colour" (salient object) per region,
    then a second average across frames (e.g. trimean of trimeans).
  - Method chosen by content: slow scenes -> dominant, normal -> trimean, action -> feature colour. Very dark trimean ->
    use a feature colour instead ("if a dark scene would result in a trimean ... of a very dark color, it is better to
    determine the color of a feature in the scene").
  - Smoothing: recursive filter `AC_n = (1-a)*C_n + a*AC_(n-1)`. "Subtle" = more history. Admits lamps lag the screen.
  - On transitions (scene cut, pause, resume, channel change, overlay) reset or weaken the filter so lamps don't lag.
  - Between colours, path chosen in CIELAB (direct / via max saturation / desaturated), lightness path can be a parabola.
  - App: intensity Subtle / Moderate / High / Extreme (Subtle = smooth, fewer transitions; High/Extreme = rapid
    changes), brightness separate. Video / Music / Game modes.
- **Philips Ambilight** (TV manuals): Follow video styles Standard, Natural, Vivid (daylight), Game, Sports/Football,
  Comfort (quiet evening), Relax (lounge, gentle fades). Users note Natural goes dark when edges are black.
  **Follow audio "Lumina" = "mixes audio dynamics with video colours", ideal for music videos.** That is our `av` mode.
  Philips-commissioned tests: >70 % say surround light improves perceived contrast, depth and vividness; reduced
  screen-to-room luminance contrast reduces eye strain (LRC).
- **Hyperion.ng** (source read):
  - Smoothing `linear` (default): settle to target in `time_ms` 150 at 25 Hz updates; `decay` = weighted moving window
    with optional dithering (error carry-over); `updateDelay` frames FIFO for AV sync.
  - LED colour: mean (default), mean squared, dominant (exact most frequent RGB), dominant advanced = k-means K=3
    (seeds black, green, white), output = centroid of largest cluster.
  - Black borders: pixel black if all channels < 5 %; scan lines at 1/3 and 2/3; a new border is accepted after 50
    consistent frames (600 for "no border"); up to 10 inconsistent frames ignored.
  - Colour defaults: gamma 2.2/channel, temperature 6600 K, backlight threshold 0.
- **HyperHDR** (wiki): float pipeline end to end; default smoothing "Hybrid Physics": linear pacer + damped spring
  output (inertia/overshoot). YUV variant limits luminance change per step to stop "sudden, jarring flashes".
  Old integer delta-blocking froze slow fades; replaced by float hysteresis ("anti-flickering filter").
  Pipeline order: colour temperature -> calibration in linear float -> to sRGB once -> gamma -> brightness/saturation
  -> minimal backlight -> power limit. Windows HDR on makes desktop-duplication capture over-bright/washed out
  (issue #689; fix = GPU shader correction; newer Windows Graphics Capture handles HDR better).
- **Govee DreamView (desktop)**: Movie vs Game sub-modes; "Screen Color Rendering Mode" trades quality vs CPU, GDI+
  fallback. No algorithm published. Combined video+audio only marketed on one kit, not documented.

## 3. Our current implementation vs findings

| Topic | Ours (sync.py) | Best practice found | Gap |
|---|---|---|---|
| Capture | dxcam DXGI, 12x stride, 60 fps | same (Ambit, Govee) | HDR desktops wash out |
| Area | whole screen, auto bar crop per frame | Ambilight/Ambit sample edges; centre pushed outward | strip sits behind the monitor: edges matter more |
| Colour pick | hue histogram weighted S^2*V, blended with mean by "vibrancy" (x8 boost) | cluster (octree/k-means 3-4) then score with share gate >10 % (Ambit) or largest cluster (Hyperion) | small saturated UI elements can win; two similar clusters can flip-flop |
| Temporal | exponential tau 120 ms, snap 30 ms on big jumps | exp/linear 150 ms + reset on cuts (Hue, Hyperion); luminance rate limit (HyperHDR) | no flash limiter, no hysteresis on chosen colour |
| Dark scenes | min_bright floor, keeps hue | feature colour when very dark (Hue patent); min background brightness (Ambit) | OK |
| Presets | one smoothing slider | Movie / Game / Relax (Ambilight, Ambit, Hue intensity) | no presets |
| Music + Screen | hue from screen, brightness = music level^2 only | Lumina: audio dynamics x video colours | screen brightness ignored: dark film scene + loud audio = full blast |

## 4. Plan (2026-12-11; step 5 dropped: HDR was off on the test PC)

Implemented 2026-12-11: steps 1-4 and 6 (final numbers in `sync.py`, mirrored in `docs/sync.js`). Differences from the
plan: continuity bonus = 0.5 x (1 - RGB distance / sqrt 3); presets are buttons that set the existing smoothing and
saturation sliders; flash safety = a big jump must persist 40 ms before the fast "cut" snap (instead of a luminance
rate limiter). Timing: 4.8 ms/frame on a real 2560x1440 capture (was ~11 ms before vectorising k-means).
Confirmed on the strip: colours look right; brightness boost 3.0 chosen as default.

Original plan:

1. Colour pick: quantise the downsampled frame into <= 4 clusters (small k-means in linear RGB), score like Ambit
   (`2*share^0.6 + S + 1.3*V^1.5`, colour terms gated by share/S/V) plus a continuity bonus for the cluster nearest
   the previous output (hysteresis, stops flip-flop). Keep `average` style as is.
2. Edge weighting: weight pixels by distance to screen centre (edges count more), matching strip position.
3. Temporal: keep exponential + cut snap; add a max luminance change per second (flash safety, as HyperHDR) and an
   intensity-like preset: Movie (slow, natural), Game (fast, punchy), Relax (very slow).
4. Music + Screen: brightness = screen brightness x (1 - depth + depth*music), beats add a pulse on top,
   hue from screen with slower screen smoothing. Depth from `intensity`.
5. HDR: detect Windows HDR and correct the capture (or tell the user). Needs a check on the user's monitor.
6. Tests: synthetic frames (speck vs large region, two-cluster flip-flop, dark scene, letterbox, cut), av brightness.

## 5. Open items

- Music + Screen captures the screen on every audio hop (~94/s). Whole app in this mode on the test PC: ~7 % GPU, ~65 % of one CPU core (not the main load there, but the obvious saving). Capping capture to ~30/s would cut that with no visible change (screen colour is smoothed anyway).
- Web app and macOS/Linux builds use the same algorithm; screen capture there is browser `getDisplayMedia` / `mss`.

## 6. Games (CS:GO on Windows, 2026-12-12)

- Exclusive-fullscreen games: DXGI desktop duplication returned live frames interleaved ~50 % with one frozen
  old frame (from when the game took over the display), both reported as real updates. The strip flickered between
  the live scene and the old one. Fix: drop any frame that exactly repeats an older one (live frames never do).
  Fullscreen Windowed avoids the problem.
- A fullscreen mode switch (alt-tab, stretched resolution) can kill the capture; the grabber now releases and
  recreates it.
- Instant colour/brightness switches looked janky in games. Smoothing is now two exponential stages (eases in, no
  first-frame jump; Game preset lands in ~120 ms) and scene cuts take ~150 ms instead of ~30 ms. In Music + Screen,
  the music level goes through an attack/release envelope (70 / 350 ms), so gunshots swell instead of jumping.
  On a 15 s recording the largest per-update step fell from 135 to 13 (Music + Screen) and 53 to 30 (Screen).
- Per-zone edge picking (Ambit style: edge zones pushed outward, anchor pixel, then the zone colours clustered) was
  compared on the same recording. For a single-colour strip it was worse: on Mirage the sky-blue top edge outvoted
  sand split into shades, and it flipped more (22 vs 9 times in 673 frames). Kept the whole-frame, edge-weighted pick.
- Strip update rate: about 45 colours/s is the Bluetooth ceiling. Removing the sleep after each confirmed write
  took it from ~40 to ~45/s and evened the gaps; other pacing tricks gained nothing.

## Sources
- Eight Group Ambit2 manual: https://www.eightgroup.com/upload/product/6451/download/EIGHT-LIMITED-Backlight-Ambit2-user-manual.pdf
- Mitsuko AmbiMotion 2.0: https://manuals.plus/asin/B0F7FBS169
- Hue patents: https://patents.google.com/patent/US11856673B2/en , https://patents.google.com/patent/US12062220B2/en
- Hue Sync reviews/intensity: https://www.macrumors.com/review/philips-hue-play-hdmi-sync-box , https://smarthomestarter.com/how-does-hue-sync-work/
- HueImmersive (open-source Hue screen sync): https://github.com/CanD42/HueImmersive
- Ambilight styles: https://manualslib.com/manual/2144126/Philips-Oled706-Series.html?page=69 , https://manualshive.com/en/manual/philips/32pfs6905/309559?page=43 , https://manualshive.com/en/manual/philips/65oled873/318576?page=32 , https://www.avforums.com/threads/difference-between-ambilight-modes.2272284/
- Ambilight perception: https://www.techradar.com/news/call-that-a-colour-tv-this-is-a-colour-tv , https://www.sciencedaily.com/releases/2006/04/060425015643.htm
- Hyperion.ng source: https://github.com/hyperion-project/hyperion.ng (LinearColorSmoothing.cpp, ImageToLedsMap.cpp, BlackBorderProcessor.cpp, schema-*.json)
- HyperHDR: https://github.com/awawa-dev/HyperHDR/wiki/Infinite-color-engine , HDR capture issue https://github.com/awawa-dev/HyperHDR/issues/689
- Govee Desktop: https://desktop.govee.com/user-manual/user-guide , https://desktop.govee.com/user-manual/faq
