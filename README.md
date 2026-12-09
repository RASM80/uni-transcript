<div align="center">

# Uni-Transcript Studio

**Self-hosted academic lecture recording, smart scheduling, AI transcription, and study-note studio.**

<p>
  <strong>English</strong> &nbsp;|&nbsp; <a href="README.fa.md">فارسی (Persian)</a>
</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3b82f6.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-10b981.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Backend-FastAPI-009688.svg" alt="FastAPI">
  <img src="https://img.shields.io/badge/Engines-Gemini%20%2B%20Local%20Whisper-8b5cf6.svg" alt="Gemini + Whisper">
  <img src="https://img.shields.io/badge/UI-Desktop%20%2B%20Mobile%20%7C%20Dark%20%26%20Light-f59e0b.svg" alt="Desktop + Mobile Studio UI">
</p>

</div>

---

## Table of Contents

1. [Overview](#overview)
2. [5-Minute Quick Start (Install Guide)](#5-minute-quick-start-install-guide)
3. [Web Studio](#web-studio)
4. [Calendars & Course Timing](#calendars--course-timing)
5. [Prompt Studio & Lexicon Memory](#prompt-studio--lexicon-memory)
6. [Mobile Companion & LAN Recording](#mobile-companion--recording-over-lan)
7. [CLI & Local Whisper Models](#cli--local-whisper-models)
8. [Configuration (`.env`) & Data Layout](#configuration-env--data-layout)
9. [Troubleshooting & Tests](#troubleshooting--tests)
10. [License](#license)

---

## Overview

- **Self-hosted & private:** Audio, transcripts, courses, prompts, and keys live locally in gitignored `data/`, `Voice/`, and `output/`.
- **Academic & bilingual aware:** Per-course glossaries, custom prompts, and self-learning phonetic corrections handle STEM jargon and bilingual speech.
- **Dual UI:** Responsive Desktop + Mobile studio (`Dark`/`Light`, inline SVGs, instant `EN LTR` / `FA RTL`, QR mobile pairing).
- **Dual engines:** **Google Gemini Cloud** (chunked processing, sticky per-file fallback, FIFO queue, optional Stage 2 study notes) + optional offline **Local Whisper** (`CUDA` / `MPS` / `CPU`).
- **Flexible calendars:** **Gregorian** and **Jalali**, configurable week start, IANA timezone, per-course bounds, and 4 schedule modes.

---

## 5-Minute Quick Start (Install Guide)

You do **not** need to hand-edit any JSON files or export environment variables in your terminal to get started. Everything can be configured right inside the Web UI.

### Step 1: Install Prerequisites

1. **Python 3.10 or newer** — download from [python.org](https://www.python.org/downloads/).
2. **FFmpeg & FFprobe** (required for audio processing and chunking):
   - **Windows (PowerShell):**
     ```powershell
     winget install Gyan.FFmpeg
     ```
   - **macOS (Homebrew):**
     ```bash
     brew install ffmpeg
     ```
   - **Ubuntu / Debian Linux:**
     ```bash
     sudo apt update && sudo apt install -y ffmpeg
     ```
3. **Google Gemini API Key** (free tier available) — create one at [Google AI Studio](https://aistudio.google.com/apikey) *(optional if you only use offline Local Whisper)*.

### Step 2: Single-Run Automated Install (Recommended)

The installer checks Python `3.10+` and FFmpeg, creates `./env`, installs dependencies, initializes `data/` and `.env` (non-destructively), and offers to launch the Web Studio:

**Windows (PowerShell):**
```powershell
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
.\install.ps1
```
*(Or one-line remote install in PowerShell: `irm https://raw.githubusercontent.com/RASM80/uni-transcript/main/install.ps1 | iex`)*

**macOS / Linux / Windows (Git Bash or WSL):**
```bash
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
chmod +x install.sh
./install.sh
```
*(Or one-line remote install: `curl -fsSL https://raw.githubusercontent.com/RASM80/uni-transcript/main/install.sh | bash`)*

> **Installer Flags:** Add `--whisper` (`-Whisper` in PowerShell) to also install offline Local Whisper dependencies, `--start` (`-Start`) to launch immediately, or `--no-start` (`-NoStart`) for headless setups.

<details>
<summary>Manual Installation (Alternative)</summary>

**Windows (PowerShell):**
```powershell
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
python -m venv env
.\env\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux (Bash/Zsh):**
```bash
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
python3 -m venv env
source env/bin/activate
pip install -r requirements.txt
```

*(Optional — only if you want offline Local Whisper transcription):*
```bash
pip install -r requirements-whisper.txt
```

</details>

### Step 3: Launch the Studio

```bash
python run_dashboard.py
```

Terminal prints `http://localhost:8000`, your LAN URL + QR code, FFmpeg status, and default PIN.

### Step 4: Sign In & Setup Wizard

1. Open `http://localhost:8000` and sign in with initial PIN **`123456`**.
2. Complete the **Setup Wizard**: language (`EN`/`FA`), calendar (`Gregorian`/`Jalali`), semester dates, optional Gemini API key, and your personal PIN.

---

## Web Studio

| Section | Key Capabilities |
|---|---|
| **Schedule** | Weekly/course-grouped sessions, status filters, audio linking, holiday toggles. |
| **Courses** | **Basic & Timing** (color, instructor, dates, schedule mode, slots) + **AI Knowledge & Prompts** (language, keywords, glossary, custom Stage 1/2 prompts). |
| **Upload & Files** | Resumable multi-file chunked upload (`.m4a`, `.mp3`, `.wav`, `.ogg`, `.opus`, `.webm`, `.flac`, `.mp4`), queue controls, safe audio trash. |
| **Transcribe** | Cloud **Gemini** or offline **Local Whisper**, model order, Stage 2 `--polish`, chunk duration, sticky per-file fallback, live SSE + FIFO queue. |
| **Transcripts** | Synced audio player, clickable `[HH:MM:SS]` jumps, search, Raw / Notes toggle, export to **TXT / SRT / MD**. |
| **Lexicon** | Per-course base vocabulary and auto-learned phonetic rules. |
| **Settings Studio** | **General & Calendar**, **API & Engine** (API key test, editable model catalog, Geo-Guard), **Prompt Studio**, **Security** (Change PIN). |

---

## Calendars & Course Timing

- **Dual Calendars:** Switch `Gregorian` <-> `Jalali` in **Settings -> General & Calendar** (auto-converts dates).
- **Week & Timezone:** `Monday`/`Sunday`/`Saturday` week start + any IANA timezone.
- **Course Bounds:** Inherit semester dates or override `Start Date` / `End Date` per course.
- **Schedule Modes:** `weekly` (multi-slot same-day supported), `biweekly`, `ad_hoc`, `undated`.

---

## Prompt Studio & Lexicon Memory

- **Prompt Studio:** 1-click presets (`English Academic`, `Bilingual Persian–English`, `General Verbatim`), editable global Stage 1/2/Polish templates, plus per-course prompt overrides.
- **Phonetic Memory:** Stage 2 audits feed recurring term fixes into `data/lexicon_memory.json` for automatic injection into future Stage 1 runs.

---

## Mobile Companion & Recording Over LAN

Scan the terminal QR code (or open `http://<your-ip>:8000/?view=mobile`):
- Audio uploads work over plain `http://`.
- **Live in-browser mic recording on mobile** requires **HTTPS** (browser security rule on LAN IPs): generate certs via `mkcert` (or use Caddy/Nginx/Tailscale), set `SSL_CERTFILE` & `SSL_KEYFILE` in `.env`, and restart `run_dashboard.py`.

---

## CLI & Local Whisper Models

### Gemini Cloud (`api_transcribe.py`)

```bash
python api_transcribe.py Voice/lecture.m4a --dry-run          # Verify FFmpeg + pipeline (no API call)
python api_transcribe.py Voice/lecture.m4a -c auto --polish   # Auto-detect course + Stage 2 notes
python api_transcribe.py Voice/lecture.m4a -c intro_cs --resume
python api_transcribe.py Voice/ -s 600 --skip-existing
python api_transcribe.py Voice/ --batch --detach
python api_transcribe.py --check-batch
```

### Local Whisper (`transcribe.py`) & Separate Model Downloads

Requires `pip install -r requirements-whisper.txt`. Auto-detects `cuda` / `mps` / `cpu`.

- **Auto or Separate Offline Download:** On first run, `transcribe.py` downloads missing checkpoints to `whisper_models/` (configurable via `WHISPER_MODELS_DIR`). You can also download the model files **separately in advance** (e.g., on another machine or browser) and place them directly in `whisper_models/` — `transcribe.py` detects existing local `.pt` files and loads offline with zero network calls.
- **Supported Model Files:** Official **`openai-whisper` PyTorch checkpoints (`.pt`)** only *(CTranslate2 / `faster-whisper` or `ggml`/`gguf` `.bin` files are not used)*:

| CLI Flag | Local File in `whisper_models/` | OpenAI Whisper Hub ID | Notes |
|---|---|---|---|
| `--model turbo` *(default)* | `large-v3-turbo.pt` | `turbo` | Recommended speed/accuracy balance |
| `--model v3` | `large-v3.pt` | `large-v3` | Maximum multilingual accuracy |

```bash
python transcribe.py Voice/lecture.m4a --course intro_cs --model turbo --out-dir output --enhance
python transcribe.py Voice/lecture.m4a --language en --device auto --model v3 --out-dir output
```

### Study-Note Polisher (`polish_notes.py`)

```bash
python polish_notes.py output/lecture/lecture_raw.txt --course intro_cs --clip
python polish_notes.py output/lecture/lecture_raw.txt --course intro_cs --api gemini
```

---

## Configuration (`.env`) & Data Layout

| Env Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | *(empty)* | Gemini API key (or set via Settings UI) |
| `DATA_DIR` / `VOICE_DIR` / `OUTPUT_DIR` | `data` / `Voice` / `output` | Mutable configs, audio, and transcript directories |
| `WHISPER_MODELS_DIR` | `whisper_models` | Directory containing local Whisper `.pt` checkpoints |
| `HOST` / `PORT` / `ROOT_PATH` | `0.0.0.0` / `8000` / *(empty)* | Bind address, port, and reverse-proxy subpath |
| `SSL_CERTFILE` / `SSL_KEYFILE` / `HTTPS_ONLY` | *(empty)* / `false` | Direct TLS certs or secure cookie behind HTTPS proxy |
| `ALLOWED_ORIGINS` / `TRUST_PROXY_HEADERS` | *(local+LAN)* / `false` | CORS allowlist and `X-Forwarded-For` trust |
| `MAX_UPLOAD_CHUNK_MB` / `MAX_UPLOAD_TOTAL_CHUNKS` | `25` / `500` | Upload safety caps |
| `GEO_GUARD_ENABLED` / `GEO_GUARD_BLOCKED_COUNTRIES` | `false` / `IR` | Opt-in outbound region guard |

- **Git-tracked templates:** `templates/*.example.json`
- **Local runtime state (`data/`, gitignored):** `app_config.json`, `courses_config.json`, `course_schedule.json`, `prompts_config.json`, `models_config.json`, `lexicon_memory.json`, `.web_auth.json` (`scrypt`), `.web_sessions.json`, `server.log`, `.trash/`.
- **Healthcheck:** `GET /healthz` returns unauthenticated server, FFmpeg, and Whisper availability status.

---

## Troubleshooting & Tests

- **FFmpeg missing:** Install FFmpeg and reopen terminal (`ffmpeg -version`).
- **Forgot PIN:** Stop server, delete `data/.web_auth.json`, restart (`123456`).
- **Updates:** Run `git pull` and `pip install -r requirements.txt` — `data/`, `Voice/`, and `output/` stay untouched.

```bash
python -m unittest discover -p "test_*.py" -v
node --check static/js/icons.js static/js/i18n.js static/js/ui_effects.js static/js/settings_studio.js static/js/upload_manager.js static/js/app.js static/js/mobile.js
```

---

## License

Released under the [MIT License](LICENSE).
