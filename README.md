# Muse-Native-Live (Jarvis)

An always-on, Alexa/Siri-style Windows voice assistant that uses **your personal [muse.ai](https://muse.ai) account as the main engine** (with all of your existing automations, connectors, memory, and scheduled tasks) and **Gemini Live / TTS** strictly as the voice I/O bridge.

```
Microphone (16 kHz PCM, mono)
  │
  ├─► Offline Wake Word (Vosk "Jarvis", ~40 MB local model — zero cloud cost while idle)
  │     └─ Plays Siri/Google-Dot-style "drrrrrn" chime + pops top-center Siri pill
  │
  ├─► Speech-to-Text: gemini-3.5-transcribe-live (85+ languages auto-detect, SMART mode)
  │     └─ Streams live interim transcripts to the overlay
  │
  ├─► Multilingual Stop Check (instant local list + gemini-3.5-flash-lite fallback)
  │     └─ Stops TTS mid-sentence or cancels Muse in any language Gemini understands
  │
  ├─► Main Engine: Your personal muse.ai account (via muse-cli Noise-XX WebSocket)
  │     └─ Executes your automations, Gmail/GitHub/Drive connectors, and replies
  │
  └─► Text-to-Speech: gemini-3.8-flash-lite-tts (24 kHz PCM streaming)
        ├─ Automatic 429 quota rotation across Gemini TTS models
        └─ Free unlimited neural fallback via edge-tts + miniaudio
```

---

## What It Can Do (Capabilities)

- **Hands-Free Always-On Wake Word (`"Jarvis"`):** Stays running silently in the background on Windows using a tiny offline Vosk model (`~40 MB`, zero idle API usage) and wakes on `"Jarvis"` with a Siri/Google-Dot-style *"drrrrrn"* chime.
- **Siri-Style Live Top-Center HUD:** Drops down smoothly right below your camera without stealing focus (`click-through`), pulsing to your mic & speaker audio levels while displaying **live user transcripts** and **progressive spoken captions**.
- **Natural Follow-Up Conversations:** Keeps listening for `4` seconds after each reply so you can answer or ask follow-ups without repeating `"Jarvis"`, then disappears automatically when you're done.
- **Interrupt / Stop in Any Language or Hotkey (`Ctrl + Shift + X`):** Say *"stop"*, *"shut up"*, *"ruko"*, *"band karo"*, *"thamba"*, *"arrête"*, *"para"*, *"止めて"*, etc. — or press **`Ctrl + Shift + X`** globally from any app — to immediately cut listening, Muse waiting, or TTS audio, hide the overlay, and return to wake-word listening.
- **Alexa-Style Local Laptop Control (`local_actions.py`):**
  - **YouTube & Spotify:** *"Play Believer on YouTube"* (auto-finds & plays the top video), *"Play lo-fi on Spotify"*.
  - **Media & Volume:** *"Pause"*, *"Resume"*, *"Next track"*, *"Previous song"*, *"Volume up/down"*, *"Set volume to 40%"*, *"Mute / Unmute"*.
  - **Apps, Settings & Search:** *"Open VS Code / Chrome / Calculator / Notepad / Spotify / Bluetooth settings / Wi-Fi / Downloads"*, *"Search Google for ..."*.
  - **Timers & System Info:** *"Set a timer for 5 minutes"* (rings & announces when done), *"Cancel timer"*, *"What time/date is it?"*, *"Battery status"*, *"Take a screenshot"*, *"Lock screen"*.
- **Full Access to Your Personal `muse.ai` Agent & Automations:** Because `muse.ai` is the main engine (via `muse-cli`), anything your Muse account can do works by voice — checking Gmail, summarizing GitHub/LinkedIn/DMs, creating/editing scripts or files in your drives, running scheduled tasks, web research, reminders, goals, and custom MCP connectors.
- **Multilingual Auto-Detect STT & Resilient TTS:** Transcribes 85+ languages (including mixed Hinglish/English) via `gemini-3.5-transcribe-live` and speaks back via `gemini-3.8-flash-lite-tts` with automatic `429` quota rotation across Gemini TTS models plus unlimited `edge-tts` neural voice fallback.
- **Zero-Touch Background Reliability:** Runs via Windows Task Scheduler (`pythonw.exe`, no terminal window), auto-starts at login in ~1–2 seconds, survives IDE/terminal restarts, auto-recovers the mic after laptop sleep/wake, and handles full UTF-8 output cleanly.

---

## Features

- **Personal `muse.ai` Account as the Brain:** Sends transcribed speech to your personal `muse.ai` VM via `muse-cli` (or optional `webhook` / `meta_api` / `echo` backends), so all your existing Muse automations, memory, and connectors work out of the box.
- **Offline `"Jarvis"` Wake Word:** Uses Vosk (`vosk-model-small-en-us-0.15`, auto-downloaded once to `models/`) for standalone `"Jarvis"` detection with zero idle API calls. Also supports `openWakeWord` (`hey_jarvis`) via `WAKE_WORD_ENGINE=openwakeword`.
- **Siri-Style Top-Center Overlay (`PyQt6`):**
  - Borderless, always-on-top, click-through translucent glass pill (`WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`) positioned right below your webcam — never steals focus.
  - Swirling iridescent Siri orb & border reactive to live mic and TTS audio levels at 60 FPS.
  - Displays live user speech while listening, your prompt while Muse thinks, and progressive captions while Jarvis speaks.
  - Automatically opens a 4-second follow-up listening window after each reply, then collapses cleanly when idle.
- **Multilingual STT & Mid-Conversation Stop (85+ Languages + Hotkeys):**
  - Press **`Enter`** while Jarvis is listening to finish immediately and send (ignoring other people's voices).
  - `gemini-3.5-transcribe-live` auto-detects 85+ languages (English, Hindi, Hinglish, Marathi, Spanish, French, Japanese, Arabic, etc.).
  - Say stop in **any language** (e.g., *"stop"*, *"shut up"*, *"ruko"*, *"band karo"*, *"thamba"*, *"arrête"*, *"para"*, *"止めて"*) mid-TTS, while Muse is thinking, or after the wake word to immediately cut audio and return to wake-word listening.
- **Resilient TTS Pipeline:** Starts with `gemini-3.8-flash-lite-tts`, rotates across other Gemini TTS quota buckets (`gemini-3.8-flash-tts`, `gemini-3.1-flash-tts-preview`, `gemini-2.5-flash-preview-tts`) on `429 RESOURCE_EXHAUSTED`, and falls back seamlessly to Microsoft Neural `edge-tts` (`en-GB-RyanNeural` / `hi-IN-MadhurNeural`).
- **True Background & Auto-Start (Windows):** Runs independently under Windows Task Scheduler (`pythonw.exe`, no CMD/PowerShell window), survives IDE/terminal restarts, auto-starts on login in ~1–2 seconds, auto-recovers the mic stream after Windows sleep/wake, and rotates logs (`jarvis.log`).

---

## Project Structure

```
.
├── main.py                     # CLI entrypoint, Qt main thread + daemon worker, PID lock, rotating logs
├── install.ps1                 # One-command Windows installer (winget Python/Git + setup wizard)
├── pyproject.toml              # Package metadata exposing `jarvis` / `muse-jarvis` CLI commands
├── start_jarvis.ps1            # Unified launcher (-Background, -Stop, -Status, -InstallStartup)
├── start_jarvis.bat            # Double-click silent background launcher
├── start_jarvis_background.ps1 # Delegates to start_jarvis.ps1 -Background
├── requirements.txt
├── .env.example                # Safe template (copy to .env — never commit .env)
├── jarvis/
│   ├── config.py               # Environment-driven Settings dataclass
│   ├── audio.py                # MicStream, PCMPlayer, RMS energy, synthesized wake/ready/ack chimes
│   ├── wake_word.py            # VoskWakeWordDetector ("jarvis") & WakeWordDetector (openWakeWord)
│   ├── gemini_stt.py           # gemini-3.5-transcribe-live WebSocket STT + barge-in snippet STT
│   ├── gemini_tts.py           # Streaming Gemini TTS + 429 rotation + edge-tts fallback
│   ├── stop_intent.py          # Fast multilingual stop matcher + gemini-3.5-flash-lite fallback
│   ├── hotkey.py               # Global Win32 RegisterHotKey listener (Ctrl+Shift+X stop)
│   ├── local_actions.py        # Alexa-style local Windows control (YouTube, media, volume, apps, timers)
│   ├── setup_wizard.py         # Interactive CLI setup wizard (auto-detect, wake word, keys, hotkeys)
│   ├── cli.py                  # `jarvis` console command router
│   ├── paths.py                # Resolves repo or ~/.jarvis config/model paths
│   ├── muse_bridge.py          # Pluggable Muse backend (muse_cli, webhook, meta_api, echo)
│   ├── overlay.py              # PyQt6 Siri-style top-center overlay widget & controller
│   ├── ui_events.py            # Thread-safe OverlayListener protocol & NullOverlay
│   ├── text_utils.py           # Markdown/code/URL sanitizer for natural spoken output
│   └── daemon.py               # Always-on orchestration loop, follow-up window, barge-in monitor
└── tests/
    ├── test_muse_bridge.py
    ├── test_pipeline.py
    ├── test_stop_intent.py
    └── test_text_utils.py
```

---

## Quick Install (One Command)

### Option A: Windows One-Liner (Recommended — like `winget` / `npm`)

Installs Python 3.12 + Git (if missing via `winget`), sets up Jarvis, and opens the **interactive CLI Setup Wizard** automatically:

```powershell
irm https://raw.githubusercontent.com/jadhavJester/Muse-Native-Live/main/install.ps1 | iex
```

### Option B: Install as a Python CLI Package (`pip` / `uv`)

```powershell
pip install git+https://github.com/jadhavJester/Muse-Native-Live.git
jarvis setup
```

*(The wizard auto-detects your mic/speakers and `muse-cli`, offers to install/link `muse-cli`, and lets you customize your wake word, `GEMINI_API_KEY`, stop/send hotkeys, overlay, and Windows auto-start.)*

### Option C: Manual Clone Setup

### 1. Create Virtual Environment & Install Dependencies

Requires **Python 3.10+** (tested on Python 3.12 on Windows):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure `.env`

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set your `GEMINI_API_KEY` from Google AI Studio.

### 3. Connect Your Personal `muse.ai` Account

Because the consumer `muse.ai` app has no public end-user chat REST API, the default `muse_cli` backend uses [`muse-cli`](https://github.com/nikships/muse-cli) over the encrypted Noise-XX WebSocket using your browser session:

```powershell
pip install muse-cli
muse-cli auth export
```

*(Alternatively, set `MUSE_BACKEND=echo` in `.env` to test wake-word + Gemini STT/TTS without Muse, or use `webhook` / `meta_api`.)*

### 4. Verify Setup

```powershell
.\.venv\Scripts\python.exe main.py --check
.\.venv\Scripts\python.exe main.py --list-devices
```

---

## Running Jarvis

### Unified Launcher (`start_jarvis.ps1` / `start_jarvis.bat`)

```powershell
# Run in foreground (live console logs)
.\start_jarvis.ps1

# Run silently in background via Windows Task Scheduler (survives terminal restarts)
.\start_jarvis.ps1 -Background

# Check status or stop
.\start_jarvis.ps1 -Status
.\start_jarvis.ps1 -Stop

# Enable / disable automatic startup on Windows login
.\start_jarvis.ps1 -InstallStartup
.\start_jarvis.ps1 -UninstallStartup
```

Or double-click **`start_jarvis.bat`** to launch silently in the background.

### Diagnostic & Preview Commands

```powershell
.\.venv\Scripts\python.exe main.py --demo-overlay            # Preview Siri animation below camera
.\.venv\Scripts\python.exe main.py --no-overlay              # Run headless without GUI overlay
.\.venv\Scripts\python.exe main.py --no-wake                 # Run one voice turn immediately
.\.venv\Scripts\python.exe main.py --text "Hello Muse" --speak
```

---

## Key Environment Variables (`.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | *(required)* | Google Gemini API key (STT, TTS, stop-intent) |
| `GEMINI_STT_MODEL` | `gemini-3.5-transcribe-live` | Live streaming STT model |
| `GEMINI_STT_LANGUAGES` | *(blank = auto)* | Comma-separated BCP-47 codes, or blank for 85+ language auto-detect |
| `GEMINI_TTS_MODEL` | `gemini-3.8-flash-lite-tts` | Primary TTS model (auto-rotates on `429`) |
| `GEMINI_TTS_VOICE` | `Fenrir` | Prebuilt Gemini TTS voice (`Fenrir`, `Kore`, `Aoede`, etc.) |
| `GEMINI_INTENT_MODEL` | `gemini-3.5-flash-lite` | Fast multilingual stop-intent classifier |
| `MUSE_BACKEND` | `muse_cli` | `muse_cli`, `webhook`, `meta_api`, or `echo` |
| `WAKE_WORD_ENGINE` | `vosk` | `vosk` (standalone `"jarvis"`) or `openwakeword` (`"hey_jarvis"`) |
| `WAKE_WORD_MODEL` | `jarvis` | Wake phrase / model name |
| `FOLLOWUP_WINDOW_SECONDS` | `4.0` | Seconds to stay listening after a reply (`0` to disable) |
| `SPEECH_RMS_THRESHOLD` | `300` | Mic RMS threshold for speech/silence detection |
| `BARGE_IN_RMS_THRESHOLD` | `520` | Higher RMS threshold to detect speech over TTS speaker echo |
| `STOP_HOTKEY` | `ctrl+alt+x` | Global hotkey to stop listening/thinking/speaking mid-turn |
| `FINISH_HOTKEY` | `enter` | Hotkey active only while listening to send transcript immediately |
| `ENABLE_OVERLAY` | `true` | Enable/disable the top-center Siri overlay |

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
