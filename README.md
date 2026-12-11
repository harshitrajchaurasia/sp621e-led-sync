# sp621e-led-sync

Free, open-source Windows controller for **SP621E Bluetooth LED strips**: screen sync (ambient light), music sync, both together, 142 built-in effects and solid colours, from a small window or the system tray.

Built for the **Beaming Lights "SmartSync / AuraSync RGBIC Monitor Backlight"**, which uses the SP621E controller (WS2812B strip). Other strips whose Bluetooth name starts with `SP6` should work too.

> Unofficial project. Not affiliated with, endorsed by or supported by Beaming Lights or the controller maker. All trademarks belong to their owners.

## Features

- **Screen sync**: the strip follows the colours on your screen (games, films, videos). Picks the dominant colour the way commercial ambient-light apps do, ignores black bars and small UI elements, weights the screen edges (the strip sits behind them), with Movie / Game / Relax presets.
- **Music sync**: real beat tracking on whatever your PC plays (no microphone needed). Pulses on the beat, changes colour on bars, breathes in breakdowns, flashes on drops. Intensity and palette settings.
- **Music + Screen**: colour from the screen, brightness from the music (like Ambilight "Lumina").
- **Effects**: all 142 built-in effects by name, speed, solid colour picker, brightness, strip length.
- **Colour fade**: slow colour cycle driven by the PC.
- Tray icon, starts with Windows (optional), remembers your settings, one instance only.
- No account, no cloud, no telemetry.

The SP621E sets the whole strip to one colour at a time (no per-LED control), so sync modes are single-colour. For per-LED zones see [ESP32 path](docs/music-sync-research.md#4-esp32-path-per-led-zones).

## Requirements

- Windows 11 (tested). Windows 10 is untested; its Bluetooth update rate would be lower.
- Bluetooth LE adapter
- Python 3.12 to run from source or build the exe

## Download

Get the latest from [Releases](https://github.com/harshitrajchaurasia/sp621e-led-sync/releases/latest):

- `BeamingLYT.exe`: single file, no install. Double-click to run.
- `BeamingLYT-...-windows-x64.zip`: same app as a folder (starts faster). Unzip anywhere, run `BeamingLYT.exe`.
- `...-source.zip` / `app.py` + `sync.py`: Python source (see below).

Turn on "Start with Windows" from the tray menu if you want it at login. The exe is unsigned, so SmartScreen may warn: "More info" > "Run anyway", or build it yourself from source.

## Install from source

```powershell
git clone https://github.com/harshitrajchaurasia/sp621e-led-sync
cd sp621e-led-sync
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

**Option A: install as an app** (exe, Start Menu shortcut, starts with Windows in the tray):

```powershell
.\build.ps1
```

It installs to `%LOCALAPPDATA%\Programs\BeamingLYT`. Turn autostart off from the tray menu ("Start with Windows"). Re-run after updating the code (quit the app from the tray first).

**Option B: run from source:**

```powershell
.\.venv\Scripts\python app.py            # window
.\.venv\Scripts\python app.py --tray     # start hidden in the tray
.\.venv\Scripts\python app.py AA:BB:CC:DD:EE:FF   # connect to a specific address
```

## Use

1. Close the phone app (the controller accepts **one** Bluetooth connection at a time).
2. Start the app. It finds the strip by name and connects (status at the top of the window).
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

Settings: `%APPDATA%\beaminglyt.json`. Log: `%APPDATA%\beaminglyt.log`.

## Troubleshooting

- **Strip not found**: close the phone app, any other running copy, and anything else connected to the strip; make sure the strip is powered. Windows pairing is not needed.
- **Lights early or late vs the music**: adjust Light timing ms. Bluetooth headphones/speakers usually need a positive value.
- **Screen sync colours washed out**: Windows HDR on makes captured colours washed out; turn HDR off for desktop use.
- **Antivirus / SmartScreen warns about the exe**: it is built locally and unsigned. Build it yourself from this source.

## Development

```powershell
.\.venv\Scripts\python test_app.py      # self-test, prints "ok"
.\.venv\Scripts\python check_strip.py   # visual hardware test (close the app first)
```

- `app.py`: Bluetooth link, window, tray, autostart.
- `sync.py`: screen, music and fade engines (pure numpy).
- `docs/`: research and design notes behind the sync engines.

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

## License

[MIT](LICENSE)
