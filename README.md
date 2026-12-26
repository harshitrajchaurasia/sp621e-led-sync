# sp621e-led-sync

Free, open-source controller for **SP621E Bluetooth LED strips**: screen sync (ambient light), music sync, both together, 142 built-in effects and solid colours. Desktop app for Windows, macOS and Linux, plus a web version that runs in Chrome or Edge with nothing to install.

Built for the **Beaming Lights "SmartSync / AuraSync RGBIC Monitor Backlight"**, which uses the SP621E controller (WS2812B strip). Other strips whose Bluetooth name starts with `SP6` should work too.

> Unofficial project. Not affiliated with, endorsed by or supported by Beaming Lights or the controller maker. All trademarks belong to their owners.

**Try it in your browser: https://led-sync.saakura.dev/**. No strip? The page has a preview that runs the same colour engine on sample screens or a picture of yours.

![The preview: a night scene, the colour the strip would show, and the plain average for comparison](docs/preview.png)

## Features

- **Screen sync**: the strip follows the colours on your screen (games, films, videos). Picks the dominant colour the way commercial ambient-light apps do, ignores black bars and small UI elements, weights the screen edges (the strip sits behind them), with Movie / Game / Relax presets.
- **Music sync**: real beat tracking on whatever your computer plays. Pulses on the beat, changes colour on bars, breathes in breakdowns, flashes on drops. Intensity and palette settings.
- **Music + Screen**: colour from the screen, brightness from the music (like Ambilight "Lumina").
- **Effects**: all 142 built-in effects by name, speed, solid colour picker, brightness, strip length.
- **Colour fade**: slow colour cycle driven by the computer.
- Desktop app: tray icon (Windows, most Linux desktops), start at login, remembers your settings, one instance only.
- No account, no cloud, no telemetry.

The SP621E sets the whole strip to one colour at a time (no per-LED control), so sync modes are single-colour. For per-LED zones see [ESP32 path](docs/music-sync-research.md#4-esp32-path-per-led-zones).

## How screen sync picks a colour

The SP621E shows one colour on the whole strip at a time, so everything comes down to picking the right one.

```mermaid
flowchart LR
  S[Screen frame] --> A[Shrink to<br/>160 px wide]
  A --> B[Cut near-black<br/>edge rows and columns]
  B --> C[Weight edge pixels<br/>up to 4x the middle]
  C --> D[4 colour groups,<br/>pick the big, bright,<br/>saturated one]
  D --> E[Smooth, 120 ms<br/>by default]
  E --> F["A0 69 04 R G B level<br/>over Bluetooth"]
```

An average blends colours into one that is not on screen: in the preview's night scene, pink neon on dark blue averages to purple (`#440C98`) while the dominant colour stays blue (`#010498`). Details and sources: [screen-sync-research.md](docs/screen-sync-research.md) and [music-sync-research.md](docs/music-sync-research.md).

## Web app or desktop app?

| | Web app | Desktop app |
|---|---|---|
| Install | none: open the page in Chrome or Edge | download from Releases |
| Runs on | Windows, macOS, ChromeOS, Android; Linux with a Chrome flag | Windows, macOS, Linux |
| Music sync source | shared tab or screen audio (all system audio on Windows/ChromeOS), or microphone | system audio (Windows, Linux), BlackHole or microphone (macOS) |
| Screen sync | you pick the screen to share each session | automatic |
| Runs in background | while the tab stays open | tray, start at login |

Web app notes: Safari, Firefox and iPhone have no Web Bluetooth. On Linux enable `chrome://flags/#enable-experimental-web-platform-features`. The page talks to the strip directly from your browser; nothing is uploaded.

## Download (desktop app)

Get the latest from [Releases](https://github.com/harshitrajchaurasia/sp621e-led-sync/releases/latest):

| File | For |
|---|---|
| `BeamingLYT.exe` | Windows: single file, no install. Double-click to run. |
| `BeamingLYT-windows-x64.zip` | Windows: same app as a folder (starts faster). Unzip, run `BeamingLYT.exe`. |
| `BeamingLYT-macos-arm64.zip` | macOS on Apple silicon (M1 and later). Unzip, move `BeamingLYT.app` to Applications. |
| `BeamingLYT-linux-x64.tar.gz` | Linux x64. `tar -xzf BeamingLYT-linux-x64.tar.gz && ./BeamingLYT` |
| `...-source.zip`, `app.py`, `sync.py` | Python source (see below). |

The builds are unsigned:
- **Windows**: SmartScreen may warn: "More info" > "Run anyway".
- **macOS**: if it says the app is damaged or can't be opened, run `xattr -cr /Applications/BeamingLYT.app` once, then open it. Allow Bluetooth, Screen Recording (screen sync) and Microphone (music sync) when asked.
- Or build it yourself from source.

### Platform notes

- **Windows 11**: tested on real hardware. Windows 10 untested (lower Bluetooth update rate).
- **macOS**: there is no system-audio capture on macOS. Install [BlackHole](https://github.com/ExistentialAudio/BlackHole) and set up a Multi-Output Device (speakers + BlackHole) to sync to music; without it the app uses the microphone. No tray icon on macOS: closing the window quits; "Start at login" is in the window. Intel Macs: run from source.
- **Linux**: needs BlueZ, PulseAudio or PipeWire, libxcb (preinstalled on desktops), and an X11 session (screen capture uses X11; on Wayland run an X11 session for screen sync). Closing the window quits; "Start at login" is in the window; a tray icon is added where the desktop supports one.
- macOS and Linux builds are produced by CI and pass startup checks, but haven't been tested with a strip yet. Reports welcome in Issues.

## Install from source

Python 3.12. On Linux also install `python3-tk`, `libpulse0`, `libxcb-render0`, `libxcb-shm0` (Debian/Ubuntu names; most desktops already have them).

```sh
git clone https://github.com/harshitrajchaurasia/sp621e-led-sync
cd sp621e-led-sync
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .\.venv\Scripts\pip ...
.venv/bin/python app.py                          # window
.venv/bin/python app.py --tray                   # start hidden in the tray (minimised where there is none)
.venv/bin/python app.py AA:BB:CC:DD:EE:FF        # connect to a specific address
```

**Windows: install as an app** (exe, Start Menu shortcut, starts with Windows in the tray): `.\build.ps1`. It installs to `%LOCALAPPDATA%\Programs\BeamingLYT`. Re-run after updating the code (quit the app from the tray first).

## Use

1. Close the phone app (the controller accepts **one** Bluetooth connection at a time).
2. Start the app (or press **Connect strip** on the web page and pick your strip). It finds the strip by name and connects.
3. Pick a mode: **Effect**, **Music sync**, **Screen sync**, **Music + Screen** or **Colour fade**.
4. Tune in the **Sync tuning** panel. Changes apply live; **Reset tuning** restores defaults.

| Setting | What it does |
|---|---|
| Screen style | `vibrant` (dominant colour, default) or `average` |
| Screen smoothing | lower = faster, higher = calmer. Movie / Game / Relax buttons set smoothing + saturation |
| Saturation | colour punch |
| Brightness boost | lifts mid-tones so the strip doesn't look dim (1 = follow screen exactly) |
| Min glow | floor so dark scenes don't turn the strip off |
| Music style | `auto` (beat tracking, default), `spectrum`, `energy` |
| Intensity, Palette | subtle..intense; auto, party, warm, cool, neon |
| Beat sensitivity | music trigger level |
| Light timing ms | lights early/late vs sound (+ = later; Bluetooth speakers add delay) |

Settings: `%APPDATA%\beaminglyt.json` (Windows) or `~/.config/beaminglyt.json` (macOS, Linux); log next to it as `beaminglyt.log`. The web app keeps its settings in the browser.

## Troubleshooting

- **Strip not found**: close the phone app, any other running copy (desktop or web), and anything else connected to the strip; make sure the strip is powered. Pairing is not needed.
- **Lights early or late vs the music**: adjust Light timing ms. Bluetooth headphones/speakers usually need a positive value.
- **Screen sync colours washed out**: Windows HDR on makes captured colours washed out; turn HDR off for desktop use.
- **Antivirus / SmartScreen warns about the exe**: it is unsigned. Build it yourself from this source if you prefer.

## Development

```sh
python test_app.py          # desktop engine self-test, prints "ok"
node docs/sync.test.mjs     # web engine self-test, prints "ok"
python check_strip.py        # visual hardware test (close the app first)
```

- `app.py`: Bluetooth link, window, tray, autostart.
- `sync.py`: screen, music and fade engines (pure numpy).
- `docs/`: the web app (`index.html`, `app.js`, `sync.js` = port of `sync.py`, served by GitHub Pages) and research notes behind the sync engines. Keep `sync.js` in step with `sync.py`; both test files check the same cases.
- `.github/workflows/build.yml`: builds Windows, macOS and Linux packages and attaches them to each published release.

### SP621E protocol

Write characteristic `0000ffe1-0000-1000-8000-00805f9b34fb` (service `ffe0`), no pairing, no checksum. Frame `A0 <cmd> <len> <data>`:

| Command | Bytes |
|---|---|
| Power | `A0 62 01 <0/1>` |
| Effect | `A0 63 01 <id>` (`BE` = solid colour, `01`-`8E` = effects) |
| Brightness | `A0 66 01 <0-255>` |
| Speed | `A0 67 01 <1-10>` |
| Length | `A0 68 01 <1-150>` |
| Colour | `A0 69 04 <R> <G> <B> <level>` |
| Query state | `A0 70 00` (reply via notifications) |

## Costs

Free. No account, no server, no subscription: the web page and the desktop app talk to the strip directly.

## License

[MIT](LICENSE)
