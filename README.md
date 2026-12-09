<div align="center">

# Uni-Transcript Studio

**Self-hosted academic lecture recording, smart scheduling, AI transcription, and study-note studio.**

*Turn classroom recordings into accurate, timestamped transcripts, synchronized SRT subtitles, and structured study notes — built for any subject, any language, and any calendar system.*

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

1. [What Is Uni-Transcript Studio?](#what-is-uni-transcript-studio)
2. [How the Pipeline Works](#how-the-pipeline-works)
3. [5-Minute Quick Start (Beginners)](#5-minute-quick-start-beginners)
4. [Web Studio Walkthrough](#web-studio-walkthrough)
5. [Flexible Calendars & Course Timing](#flexible-calendars--course-timing)
6. [Prompt Studio & Self-Improving Lexicon](#prompt-studio--self-improving-lexicon)
7. [Mobile Companion & Recording Over LAN](#mobile-companion--recording-over-lan)
8. [Power User CLI Reference](#power-user-cli-reference)
9. [Self-Hosting, `.env` & Data Architecture](#self-hosting-env--data-architecture)
10. [Troubleshooting & FAQ](#troubleshooting--faq)
11. [Testing & Contributing](#testing--contributing)
12. [License](#license)

---

## What Is Uni-Transcript Studio?

Most transcription tools give you a raw wall of text with mangled technical terms and zero connection to your classes. **Uni-Transcript Studio** is a complete personal academic workspace that runs locally on your laptop or home server:

- **Zero-Lock-In & Privacy-First:** Your audio files, transcripts, course definitions, prompts, and API keys stay on your own machine inside a gitignored `data/` folder.
- **Built for Real University Courses:** Handles technical jargon, formulas, acronyms, and bilingual code-switching (e.g., English + Persian STEM lectures) using per-course glossaries, custom prompts, and a closed-loop phonetic correction memory.
- **Desktop + Mobile Studio UI:** Dark & Light themes with zero-flash persistence, inline SVG icons (zero external CDN requests), instant **English (LTR)** and **Persian (RTL)** switching, and terminal QR pairing for your phone.
- **Dual AI Engines (Cloud or 100% Offline):**
  - **Google Gemini Cloud:** Multimodal audio transcription with FFmpeg vocal conditioning, configurable chunk lengths, per-file sticky model fallback (with single-attempt wrap-back), FIFO job queueing, and optional Stage 2 academic polishing.
  - **Local Whisper (Optional):** Fully offline transcription via OpenAI Whisper with automatic GPU (`CUDA` / Apple `MPS`) or `CPU` detection and automatic checkpoint download.
- **Any Calendar, Any Schedule:** Supports **Gregorian (ISO-8601)** and **Jalali (Solar Hijri)** calendars, custom week start days (`Monday` / `Sunday` / `Saturday`), IANA timezones, per-course start/end dates, and 4 schedule modes (`weekly`, `biweekly`, `ad_hoc`, `undated`).

---

## How the Pipeline Works

```text
  [Phone Recorder / Upload / CLI]
                |
                v
  +----------------------------------------------------------+
  | Stage 0: Local FFmpeg Conditioning & Smart Chunking      |
  |  - Vocal bandpass filtering & loudness normalization     |
  |  - Splits long lectures into configurable chunks (15m)   |
  |  - Preserves exact true lecture clock offsets            |
  +----------------------------------------------------------+
                |
        +-------+---------------------------+
        |                                   |
        v                                   v
  [Gemini Cloud Engine]             [Local Whisper Engine]
  - Editable model catalog          - Auto GPU (CUDA/MPS) or CPU
  - Sticky per-file fallback        - 100% offline, zero API cost
  - Single-attempt wrap-back        - Unified web output layout
  - FIFO background job queue
        |                                   |
        +-------+---------------------------+
                |
                v
  +----------------------------------------------------------+
  | Stage 1: Verbatim Acoustic Transcript + Synchronized SRT |
  |  -> output/<stem>/<stem>_raw.txt                         |
  |  -> output/<stem>/<stem>.srt                             |
  +----------------------------------------------------------+
                |
                |  (Optional: Stage 2 --polish)
                v
  +----------------------------------------------------------+
  | Stage 2: Academic Study Notes + Error Audit Feedback     |
  |  -> output/<stem>/<stem>_notes.md (Obsidian-ready)       |
  |  -> Feeds learned term fixes back into lexicon_memory    |
  +----------------------------------------------------------+
```

---

## 5-Minute Quick Start (Beginners)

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
3. **Google Gemini API Key** (free tier available) — create one at [Google AI Studio](https://aistudio.google.com/apikey) *(or skip this step if you prefer 100% offline Local Whisper)*.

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

The terminal prints:
- Your **Local Desktop URL**: `http://localhost:8000`
- Your **Mobile Wi-Fi URL** + an **ASCII QR code** to open directly on your phone
- Your **FFmpeg preflight status** and **initial PIN**

### Step 4: Sign In & Complete the 30-Second Setup Wizard

1. Open `http://localhost:8000` in your browser.
2. Sign in with the initial default PIN: **`123456`**.
3. The **First-Run Setup Wizard** opens automatically on a fresh install:
   - Choose your **UI Language** (`English LTR` or `Persian RTL`) and **Calendar System** (`Gregorian` or `Jalali`).
   - Enter your **Semester Name** and **Start / End Dates**.
   - Paste your **Gemini API Key** (optional now; you can also add/test it anytime in Settings).
   - Set a **Personal PIN** (stored with salted `scrypt` hashing in `data/.web_auth.json`).
4. Click **Save & Start Using Studio** — you are ready to add courses, upload recordings, and transcribe!

---

## Web Studio Walkthrough

| Tab / Modal | What You Can Do |
|---|---|
| **Schedule** | View past, today's, and upcoming sessions grouped by academic week or course. Filter by status (`Missing Audio`, `Pending`, `Transcribed`, `Cancelled`), attach audio files to exact sessions, or toggle holiday cancellations. |
| **Courses** | Add and edit courses with two focused tabs: **Basic & Timing** (color, instructor, schedule mode, per-course start/end dates, weekly slots, custom makeup dates) and **AI Knowledge & Prompts** (language, description, filename auto-detect keywords, aliases, glossary, base vocabulary, custom Stage 1/2 prompt overrides). |
| **Upload & Files** | Drag-and-drop multiple `.m4a`, `.mp3`, `.wav`, `.ogg`, `.opus`, `.webm`, `.flac`, or `.mp4` files with resumable chunked uploads, link recordings to course sessions, add files to the transcription queue, or safely recycle audio after verifying transcripts. |
| **Transcribe (Hub)** | Choose **Google Gemini Cloud** or **Local Whisper (Offline)**, tune model priority order, toggle **Stage 2 Academic Polish (`--polish`)**, adjust **Chunk Length (minutes)**, enable automatic sticky model fallback, and monitor live chunk-by-chunk SSE progress. Multiple submissions automatically queue in a **FIFO background queue**. |
| **Transcripts** | Split-pane reader with synchronized audio player, clickable `[HH:MM:SS]` timestamps, live in-transcript search, **Raw Transcript / Polished Notes** view switcher (when Stage 2 notes exist), and 1-click export to **TXT**, **SRT**, and **Markdown (`.md`)**. |
| **Lexicon** | Browse each course's base technical vocabulary and learned phonetic corrections accumulated over the semester, and manually add domain terms. |
| **Settings Studio** | 4-tab control panel accessible from the header (and Mobile **More -> Settings**): **General & Calendar**, **API & Engine** (masked API key + Test Connection + Editable Model Catalog + Opt-in Geo-Guard), **Prompt Studio**, and **Security** (Change PIN). |

---

## Flexible Calendars & Course Timing

Not every class fits a rigid 16-week timetable. Uni-Transcript adapts to how you actually study:

- **Dual Calendars:** Switch between **Gregorian (ISO-8601)** and **Jalali (Solar Hijri)** in **Settings -> General & Calendar**. Existing semester and course dates auto-convert cleanly between calendars!
- **Custom Week Start & Timezone:** Choose `Monday`, `Sunday`, or `Saturday` as your week start day and set any IANA timezone (e.g., `UTC`, `America/New_York`, `Europe/Berlin`, `Asia/Tehran`, `Asia/Tokyo`).
- **Per-Course Date Bounds:** Leave a course's `Start Date` / `End Date` blank to inherit the global semester, or set custom dates for short workshops, half-semester modules, or late-starting seminars.
- **Four Schedule Modes per Course:**
  - **`weekly`** — Standard recurring weekly timetable slots (supports multiple slots on the same day with collision-free session keys like `cs101:2026-09-07@09:00` and `cs101:2026-09-07@14:00`).
  - **`biweekly`** — Alternating every-2-weeks classes/labs (odd weeks 1, 3, 5... or even weeks 2, 4, 6...).
  - **`ad_hoc`** — Explicit custom dates only (workshops, guest talks, review sessions).
  - **`undated`** — Self-paced courses, online MOOCs, or recorded series with no calendar dates at all.
- **Makeup & Extra Sessions:** Add custom dates directly inside any course's **Basic & Timing** editor (or via `POST /api/schedule/sessions/custom`).

---

## Prompt Studio & Self-Improving Lexicon

### Prompt Studio (`Settings -> Prompt Studio`)
Customize how the AI transcribes and polishes your lectures without touching code:
- **1-Click Presets:**
  - `English Academic (STEM / General)`
  - `Bilingual Persian–English University Lecture`
  - `General Verbatim (Non-STEM / Humanities / Meetings)`
- **Editable Global Templates:** Full editors for **Stage 1 System Prompt**, **Stage 2 System Prompt**, and **Standalone Polish Template** with safe placeholder rendering (`{course_lexicon}`, `{learned_corrections}`, `{course_title}`, `{glossary}`, `{transcript_chunk}`).
- **Per-Course Prompt Overrides:** Need special instructions for Organic Chemistry, Constitutional Law, or Statistical Inference? Set custom Stage 1 or Stage 2 prompts inside **Courses -> Edit -> AI Knowledge & Prompts**.

### Closed-Loop Phonetic Memory
When Stage 2 polishing runs, the model extracts technical mishearings (for example, `"New Man Pearson" -> "Neyman-Pearson"`) into `data/lexicon_memory.json`. Repeated corrections automatically promote to active rules and are injected into future Stage 1 prompts for that course. Language-aware normalization preserves English casing while applying Persian script unification only when Persian text is present.

---

## Mobile Companion & Recording Over LAN

Open the QR code printed by `python run_dashboard.py` (or visit `http://<your-ip>:8000/?view=mobile`) on your phone:
- **Upload existing recordings** from your phone over Wi-Fi using the chunked upload manager (works over plain HTTP).
- **Record live classroom audio** directly in your phone browser, view your schedule, read transcripts with adjustable font sizes, switch between Raw & Polished Notes, browse course lexicons, and adjust quick settings.

### Important Note on Mobile Microphone Permissions (HTTPS)
Modern iOS Safari and Android Chrome **require HTTPS** (a secure context) to grant in-browser microphone access (`navigator.mediaDevices.getUserMedia`) over a LAN IP address like `192.168.1.10`.
- Uploading pre-recorded voice memos works over plain `http://`.
- To enable **live in-browser recording** on your phone over Wi-Fi:
  1. Create a locally trusted certificate with [mkcert](https://github.com/FiloSottile/mkcert) (or place Caddy / Nginx / Tailscale HTTPS in front of port `8000`).
  2. Add `SSL_CERTFILE` and `SSL_KEYFILE` to your `.env` file.
  3. Restart `python run_dashboard.py` — the launcher automatically switches the pairing QR code to `https://`.

---

## Power User CLI Reference

All web capabilities are also scriptable from the terminal.

### 1. Cloud Gemini Transcription (`api_transcribe.py`)

```bash
# Verify FFmpeg chunking and pipeline logic locally with zero API calls
python api_transcribe.py Voice/lecture.m4a --dry-run

# Transcribe a single file (auto-detects course via linked schedule or filename keywords)
python api_transcribe.py Voice/lecture.m4a -c auto

# Transcribe with a specific course ID/alias and Stage 2 academic polishing
python api_transcribe.py Voice/lecture.m4a -c intro_cs --polish

# Resume an interrupted run reusing cached chunk transcripts
python api_transcribe.py Voice/lecture.m4a -c intro_cs --resume

# Transcribe an entire folder using custom chunk duration (10 min = 600s)
python api_transcribe.py Voice/ -s 600 --skip-existing

# Submit an asynchronous Gemini Cloud Batch job and detach
python api_transcribe.py Voice/ --batch --detach

# Reconcile and download completed Gemini Batch jobs later
python api_transcribe.py --check-batch
```

Cloud Files API cache utilities: `--sync-cache`, `--prune-cache`, `--clean-cache`.

### 2. Offline Local Whisper Transcription (`transcribe.py`)

Requires `pip install -r requirements-whisper.txt`. Automatically detects `cuda` / `mps` / `cpu` and auto-downloads the model checkpoint into `whisper_models/` if not already present.

```bash
# Transcribe locally and save directly into the Web Studio output layout (output/<stem>/)
python transcribe.py Voice/lecture.m4a --course intro_cs --model turbo --out-dir output --enhance

# Force a specific language and compute device
python transcribe.py Voice/lecture.m4a --language en --device auto --model v3 --out-dir output
```

### 3. Standalone Study-Note Polisher (`polish_notes.py`)

Prepares clean, token-optimized study-note prompts for external LLMs (NotebookLM, Claude, ChatGPT) with cross-platform clipboard support (`clip` on Windows, `pbcopy` on macOS, `xclip`/`xsel` on Linux) or direct Gemini API polishing:

```bash
# Copy polished study-note prompt to system clipboard
python polish_notes.py output/lecture/lecture_raw.txt --course intro_cs --clip

# Polish directly via Gemini API
python polish_notes.py output/lecture/lecture_raw.txt --course intro_cs --api gemini
```

---

## Self-Hosting, `.env` & Data Architecture

### Environment Variables (`.env`)

Copy `.env.example` to `.env` to customize deployment behavior. Every setting is optional:

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | *(empty)* | Google Gemini API key (can also be set in **Settings -> API & Engine**). |
| `DATA_DIR` | `data` | Directory holding all mutable user configs, schedules, lexicons, auth, and logs. |
| `VOICE_DIR` | `Voice` | Directory for uploaded/recorded lecture audio files. |
| `OUTPUT_DIR` | `output` | Directory for generated transcripts, SRT subtitles, and polished notes. |
| `HOST` / `PORT` | `0.0.0.0` / `8000` | Server bind address and port. |
| `ROOT_PATH` | *(empty)* | Subpath prefix when hosted behind a reverse proxy (e.g. `/uni-transcript`). |
| `SSL_CERTFILE` / `SSL_KEYFILE` | *(empty)* | Optional PEM cert/key paths to serve native HTTPS. |
| `HTTPS_ONLY` | `false` | Force `Secure` flag on session cookies behind an HTTPS reverse proxy. |
| `ALLOWED_ORIGINS` | *(localhost + LAN regex)* | Comma-separated CORS allowlist. |
| `TRUST_PROXY_HEADERS` | `false` | Set `true` behind Nginx/Caddy/Cloudflare so rate limiting uses `X-Forwarded-For`. |
| `MAX_UPLOAD_CHUNK_MB` | `25` | Maximum size (MB) accepted per uploaded audio slice. |
| `MAX_UPLOAD_TOTAL_CHUNKS` | `500` | Maximum chunks allowed per uploaded file. |
| `GEO_GUARD_ENABLED` | `false` | Opt-in fail-closed IPv4 region check before cloud API calls. |
| `GEO_GUARD_BLOCKED_COUNTRIES` | `IR` | Comma-separated ISO country codes blocked when Geo-Guard is enabled. |

### Clean Data vs. Template Separation

Your personal data is strictly isolated from Git-tracked code so `git pull` upgrades never cause merge conflicts or overwrite your setup:

| Path | Tracked in Git? | Role |
|---|---|---|
| `templates/*.example.json` | Yes | Clean English/Gregorian starter templates for fresh clones |
| `data/app_config.json` | No (`data/` gitignored) | UI language, calendar, timezone, Geo-Guard, engine defaults, stored API key |
| `data/courses_config.json` | No | Per-course descriptions, languages, keywords, aliases, glossaries, custom prompts |
| `data/course_schedule.json` | No | Semester bounds, courses, weekly/biweekly/custom slots, overrides, audio links |
| `data/prompts_config.json` | No | Global Stage 1, Stage 2, Polish templates & presets |
| `data/models_config.json` | No | Editable Gemini & Local Whisper model catalog |
| `data/lexicon_memory.json` | No | Closed-loop course vocabulary & learned phonetic rules |
| `data/.web_auth.json` | No | Salted `scrypt`-hashed access PIN |
| `data/.web_sessions.json` | No | Persisted TTL session tokens (survives server restarts) |
| `data/server.log` | No | Rotating server log (`5 MB x 3` backups) |
| `data/.trash/` | No | Automatic fallback trash directory on headless Linux servers |

> **Healthcheck Endpoint:** `GET /healthz` returns lightweight unauthenticated status (`{"status": "ok", "ffmpeg_ok": true, "whisper_available": ...}`) for uptime monitors and reverse proxies.

---

## Troubleshooting & FAQ

- **FFmpeg not found on startup / `/healthz` reports `"ffmpeg_ok": false`:**
  Install FFmpeg (`winget install Gyan.FFmpeg` / `brew install ffmpeg` / `sudo apt install ffmpeg`), restart your terminal so `PATH` refreshes, and verify `ffmpeg -version` and `ffprobe -version`.
- **I forgot my PIN:**
  Stop the server, delete `data/.web_auth.json`, and restart `python run_dashboard.py`. The PIN resets to `123456`, and you can set a new one in **Settings -> Security**.
- **A Gemini model returns 429 (quota exhausted) or 404 (not found):**
  Open **Settings -> API & Engine** to edit or reorder your Gemini Model Catalog (e.g., place `gemini-2.5-flash` first and `gemini-2.5-flash-lite` as fallback). During multi-chunk lectures, sticky per-file fallback automatically stays on the first working fallback model instead of repeatedly hitting the failing model on every chunk.
- **Geo-Guard blocks my connection or fails behind a corporate firewall:**
  Geo-Guard is disabled by default on fresh installs. If you turned it on and no longer need it, toggle it off in **Settings -> API & Engine** (or set `"geo_guard_enabled": false` in `data/app_config.json`).
- **How do I update to a newer version without losing my courses or transcripts?**
  Simply run `git pull` and `pip install -r requirements.txt`. All your courses, prompts, schedules, lexicons, audio, and transcripts live in gitignored `data/`, `Voice/`, and `output/` folders.

---

## Testing & Contributing

Run the full automated unit and integration test suite:

```bash
python -m unittest discover -p "test_*.py" -v
```

Syntax-check all frontend JavaScript modules (requires Node.js):

```bash
node --check static/js/icons.js static/js/i18n.js static/js/ui_effects.js static/js/settings_studio.js static/js/upload_manager.js static/js/app.js static/js/mobile.js
```

Contributions, bug reports, new prompt presets, and locale translations are welcome — feel free to open an issue or pull request!

---

## License

Released under the [MIT License](LICENSE).
