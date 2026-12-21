<div align="center">

# Muse-Native-Live (Jarvis)

**An always-on, Siri/Alexa-style Windows voice assistant powered by your personal [muse.ai](https://muse.ai) account and Gemini Live STT/TTS.**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)
[![Platform Windows](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white)](#quickstart)
[![Tests](https://img.shields.io/badge/Tests-72%20passing-22c55e)](#development)

[Quickstart](#quickstart) · [Capabilities](#capabilities) · [CLI Reference](#cli-reference) · [Architecture](#architecture) · [Configuration](#configuration)

<br>

<img src="assets/siri-overlay.jpg" alt="Jarvis Siri-Style Top-Center Overlay" width="520" />

</div>

---

## Quickstart

### Windows One-Line Installer *(Recommended)*

Installs Python 3.12 + Git (via `winget` if missing), sets up the environment, adds `jarvis` to your `PATH`, and launches the interactive setup wizard:

```powershell
irm https://raw.githubusercontent.com/jadhavJester/Muse-Native-Live/main/install.ps1 | iex
```

### Or Install via `pip`

```powershell
pip install git+https://github.com/jadhavJester/Muse-Native-Live.git
jarvis setup
```

The interactive setup wizard (`rich` + `questionary`) walks you through:
1. Auto-detecting your microphone, speakers, and `muse-cli` (with one-click install & `muse-cli auth export`).
2. Picking a **custom wake word** (`jarvis`, `alfred`, `friday`, `nova`, or any custom word via offline Vosk).
3. Adding & live-verifying your `GEMINI_API_KEY`, TTS voice, and 85+ language STT.
4. Customizing your **Stop** (`Ctrl+Alt+X`) and **Quick-Send** (`Enter`) hotkeys.
5. Enabling the Siri-style top-center overlay, Windows login auto-start, and starting Jarvis in the background.

Verify everything anytime with:

```powershell
jarvis doctor
```

<details>
<summary>Preview: Interactive CLI Setup Wizard (<code>jarvis setup</code>)</summary>
<br>

![Jarvis Setup Wizard — Wake Word Selection](assets/setup-wizard.jpg)

![Jarvis Setup Complete — Summary & Auto-Start](assets/setup-complete.jpg)

</details>

---

## Capabilities

### Voice & Siri-Style HUD
- **Offline Custom Wake Word:** Runs locally via Vosk (`~40 MB`, zero idle API cost) and wakes with a resonant Siri/Google-Dot-style chime.
- **Top-Center Dynamic Overlay (`PyQt6`):** Click-through, non-focus-stealing translucent pill right below your camera showing live user speech, Muse progress, and progressive spoken captions.
- **Natural Follow-Up Window:** Stays listening briefly after each reply (`4s` default) for follow-ups, then disappears cleanly when idle.
- **Quick-Send (`Enter`) & Instant Stop (`Ctrl + Alt + X` / Voice):** Press `Enter` while listening to send immediately (ignoring background chatter), or press `Ctrl + Alt + X` / say stop in **any language** (`"stop"`, `"ruko"`, `"band karo"`, `"arrête"`, `"para"`, `"止めて"`) to abort TTS, thinking, or listening immediately.

### Personal `muse.ai` Engine
- **Your Existing Account & Automations:** Connects to your personal `muse.ai` VM via `muse-cli` (`Noise-XX` WebSocket) — Gmail, LinkedIn, GitHub, Drive, scheduled tasks, and MCP connectors all work by voice.
- **Multi-Reply Task Tracking:** When Muse replies *"On it, sir..."* on async tasks (e.g., LinkedIn/Gmail checks), Jarvis keeps the pill alive, displays `browser-task` progress, and automatically speaks the final result when it arrives.

### Alexa-Style Local Windows Control
- **YouTube & Spotify:** *"Play Believer on YouTube"* (auto-finds & plays the top video), *"Play lo-fi on Spotify"*.
- **Media & Volume:** *"Pause"*, *"Resume"*, *"Next track"*, *"Previous song"*, *"Volume up/down"*, *"Set volume to 40%"*, *"Mute"*.
- **Apps, Settings & Search:** *"Open VS Code / Chrome / Calculator / Notepad / Spotify / Bluetooth settings / Wi-Fi / Downloads"*, *"Search Google for ..."*.
- **Timers & System Info:** *"Set a timer for 5 minutes"* (chimes & announces when done), *"Cancel timer"*, *"What time/date is it?"*, *"Battery status"*, *"Take a screenshot"*, *"Lock screen"*.

### Resilient Audio & Background Service
- **Gemini TTS Priority + Fallback:** Uses `gemini-3.8-flash-lite-tts` first, rotates across all 5 Gemini TTS models (`gemini-3.8-flash-tts`, `gemini-3.1-flash-tts-preview`, `gemini-2.5-flash-preview-tts`, `gemini-2.5-pro-preview-tts`) plus dynamic discovery on `429`, and falls back to pipelined `edge-tts` if all daily quotas are exhausted.
- **Independent Windows Service:** Runs under Windows Task Scheduler (`pythonw.exe`, no terminal window), survives IDE/terminal restarts, auto-starts at login, auto-recovers the mic after sleep/wake, and rotates logs (`jarvis.log`).

---

## CLI Reference

| Command | Description |
| :--- | :--- |
| `jarvis` | Start Jarvis (auto-opens `jarvis setup` on first run) |
| `jarvis setup` | Interactive setup wizard (wake word, API keys, hotkeys, `muse-cli`) |
| `jarvis doctor` | Full diagnostic table (`.env`, Audio I/O, Gemini key, `muse-cli`, hotkeys, service) |
| `jarvis background` | Start (or restart) Jarvis detached via Windows Task Scheduler |
| `jarvis status` | Show running PID, auto-start state, and active config directory |
| `jarvis stop` | Stop the background Jarvis service |
| `jarvis autostart` | Enable automatic startup on Windows login |
| `jarvis uninstall-autostart` | Remove Windows login auto-start |
| `jarvis start` | Run Jarvis in the foreground with live console logs |
| `jarvis demo` | Preview the Siri-style top-center overlay animation |
| `jarvis devices` | List available microphone and speaker devices |

---

## Architecture

```
Microphone (16 kHz PCM, mono)
  │
  ├─► Offline Wake Word (Vosk "jarvis" / custom word — 0 cloud cost while idle)
  │     └─ Plays Siri-style chime + drops top-center Siri pill
  │
  ├─► STT: gemini-3.5-transcribe-live (85+ languages auto-detect, SMART mode)
  │     └─ Live interim captions · Enter quick-send · Ctrl+Alt+X instant abort
  │
  ├─► Local Router (local_actions.py) & Multilingual Stop Check (stop_intent.py)
  │     └─ Handles YouTube, Spotify, volume, apps, timers, time, battery locally
  │
  ├─► Main Engine: Your personal muse.ai account (muse-cli + seq follow-up polling)
  │
  └─► TTS: gemini-3.8-flash-lite-tts -> all Gemini TTS models -> edge-tts fallback
        └─ 24 kHz PCM playback + live orb waveform + instant mid-TTS barge-in
```

---

## Configuration

Settings live in `.env` (in the repo folder when cloned, or `~/.jarvis/.env` when installed globally via `pip`).

| Variable | Default | Description |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(required)* | Google Gemini API key (STT, TTS, stop-intent) |
| `GEMINI_STT_MODEL` | `gemini-3.5-transcribe-live` | Live streaming STT model |
| `GEMINI_STT_LANGUAGES` | *(blank = auto)* | BCP-47 codes, or blank for 85+ language auto-detect |
| `GEMINI_TTS_MODEL` | `gemini-3.8-flash-lite-tts` | Primary TTS model (auto-rotates on `429`) |
| `GEMINI_TTS_VOICE` | `Fenrir` | Gemini voice (`Fenrir`, `Charon`, `Puck`, `Kore`, `Aoede`) |
| `GEMINI_INTENT_MODEL` | `gemini-3.5-flash-lite` | Fast multilingual stop-intent & local-action classifier |
| `MUSE_BACKEND` | `muse_cli` | `muse_cli`, `webhook`, `meta_api`, or `echo` |
| `WAKE_WORD_ENGINE` | `vosk` | `vosk` (any custom word) or `openwakeword` (`hey_jarvis`) |
| `WAKE_WORD_MODEL` | `jarvis` | Custom wake word or openWakeWord model |
| `FOLLOWUP_WINDOW_SECONDS` | `4.0` | Seconds to listen for follow-ups (`0` to disable) |
| `STOP_HOTKEY` | `ctrl+alt+x` | Global hotkey to abort listening, thinking, or TTS |
| `FINISH_HOTKEY` | `enter` | Scoped hotkey active only while listening to send now |
| `ENABLE_OVERLAY` | `true` | Enable/disable the top-center Siri overlay |
| `PLAY_CHIMES` | `true` | Enable/disable wake and acknowledge chimes |

---

## Project Structure

```
.
├── main.py                # CLI entrypoint, Qt main thread + daemon worker, PID lock
├── install.ps1            # One-line Windows installer (winget + venv + setup wizard)
├── pyproject.toml         # Package metadata exposing `jarvis` / `muse-jarvis`
├── start_jarvis.ps1       # PowerShell launcher (-Background, -Stop, -Status, -InstallStartup)
├── start_jarvis.bat       # Double-click silent launcher
├── .env.example           # Environment template
├── jarvis/
│   ├── cli.py             # `jarvis` subcommand router
│   ├── setup_wizard.py    # Feynman-style interactive setup & `jarvis doctor`
│   ├── service.py         # Pure-Python Windows Task Scheduler manager
│   ├── paths.py           # Repo / ~/.jarvis directory resolution
│   ├── config.py          # Environment-driven Settings dataclass
│   ├── daemon.py          # Always-on loop, follow-up window, barge-in monitor
│   ├── wake_word.py       # Offline Vosk & openWakeWord detectors
│   ├── gemini_stt.py      # gemini-3.5-transcribe-live WebSocket STT
│   ├── gemini_tts.py      # Multi-model Gemini TTS + edge-tts fallback
│   ├── stop_intent.py     # Multilingual stop-intent detector
│   ├── local_actions.py   # Alexa-style Windows actions & timers
│   ├── muse_bridge.py     # Personal muse.ai bridge & multi-reply polling
│   ├── hotkey.py          # Win32 RegisterHotKey listener
│   ├── overlay.py         # PyQt6 Siri-style top-center overlay
│   ├── ui_events.py       # OverlayListener protocol & NullOverlay
│   ├── audio.py           # MicStream, PCMPlayer, chimes, RMS energy
│   └── text_utils.py      # Spoken-text sanitizer
└── tests/                 # 72 unit tests
```

---

## Development

```powershell
git clone https://github.com/jadhavJester/Muse-Native-Live.git
cd Muse-Native-Live
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -v
```
