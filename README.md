# First Officer — MSFS 2024 A320neo Co-Pilot

Desktop voice and screen-vision Co-Pilot for Microsoft Flight Simulator 2024 (Airbus A320neo & iniBuilds A320neo V2), powered by the Gemini Live API and SimConnect. Falls back to offline mock mode automatically when MSFS is not running.

## Features

- **Voice & Interruption:** Two-way audio (`16 kHz` mic in, `24 kHz` audio out) over Gemini Live (`models/gemini-3.1-flash-live-preview`) with speech interruption, ATC Mute / Push-to-Talk hotkeys, context compression, and automatic session resumption.
- **Flight Controls & Checklists:** Executes landing gear, flaps, autobrake (`OFF` / `LO` / `MED` / `MAX`), spoiler arming, and instant takeoff/landing checklist readouts with A320neo speed guards (`VLO` / `VFE`).
- **Flight Phase Callouts:** Polls SimConnect every `200 ms` (with missing-read caching) and triggers callouts only on transitions: positive-rate gear reminder, debounced `1,000 ft` and `500 ft` AGL stabilization gates, `~650 ft` approach sight check, and `1.0 s` touchdown rollout (`Spoilers`, `Reverse green`, `Decel`).
- **On-Demand Vision:** Captures the MSFS windshield or cockpit panel via `mss` + `Pillow` only when requested or at the `~650 ft` approach trigger.
- **Desktop UI & CLI:** Edge WebView2 UI (`pywebview`) with live telemetry, voice/personality/accent controls, and plain-English colored tool logs.

## Project Layout

```text
First Officer/
├── main.py                  # Entry point, FirstOfficerAgent, SIM watcher & SOP prompt
├── voice_agent/
│   ├── agent.py             # Gemini Live session, audio buffers, hotkeys, reconnects
│   ├── config.py            # Settings/API key loader, voices, personalities, hotkeys
│   └── tools.py             # Base end_call tool declaration
├── sim/
│   ├── msfs_bridge.py       # SimConnect + iniBuilds LVAR bridge, gates & mock mode
│   ├── tools.py             # A320neo tools and human-readable log formatter
│   └── vision.py            # Window detection & JPEG cropper (windshield / panel)
├── ui/
│   ├── app.py               # WebView2 Python-JS bridge (CockpitBridgeAPI)
│   └── web/index.html       # Desktop frontend
├── installer/
│   ├── FirstOfficer_Offline.iss
│   └── FirstOfficer_Cloud.iss
├── build_windows.py         # Encrypts source into agent_vault.bin & compiles installers
├── Launch First Officer.bat
└── requirements.txt
```

## Running from Source

1. Install dependencies (Windows, Python 3.10+):
   ```powershell
   pip install -r requirements.txt
   ```
2. Set your Gemini API key in `.env`:
   ```env
   API_KEY=your_gemini_api_key_here
   ```
   Alternatively, launch the app and set the key in **Settings** (stored at `%LOCALAPPDATA%\FirstOfficer\settings.json`).
3. Start the application:
   ```powershell
   python main.py
   ```
   Run terminal-only mode with:
   ```powershell
   python main.py --cli
   ```

## Building Windows Binary & Installers

Requires `pyinstaller` and Inno Setup 6 (`ISCC.exe` path set in `build_windows.py`):

```powershell
python build_windows.py
```

Outputs in `dist/`:
- `dist/FirstOfficer/FirstOfficer.exe` — Standalone binary with AES-256-GCM encrypted `agent_vault.bin`
- `dist/FirstOfficer_Setup.exe` — Offline Windows installer
- `dist/FirstOfficer_WebSetup.exe` — Web installer (downloads `dist/FirstOfficer-win64.zip`)
