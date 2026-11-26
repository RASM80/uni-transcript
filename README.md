# Uni-Transcript

An end-to-end academic lecture recording, scheduling, transcription, and study-note pipeline designed for bilingual **Persian–English** university engineering courses. It handles heavy code-switching, technical terminology, and mathematical derivations, turning classroom audio into timestamped, Obsidian- and NotebookLM-ready study notes.

---

## Features

- **Web Control Center & Mobile Classroom Recorder (`run_dashboard.py`, `server.py`)**
  - FastAPI dashboard on port `8000` with terminal QR code pairing for instant phone-to-laptop Wi-Fi connection.
  - Touch-first mobile interface (`/mobile`) with in-browser audio recording and a resilient, chunked upload manager (`static/js/upload_manager.js`).
  - PIN-protected access (`.web_auth.json`, default PIN `123456`) with brute-force rate limiting.
- **Jalali Semester & Timetable Mapping (`course_schedule.py`, `jalali_utils.py`)**
  - Maps the university semester onto the Persian Solar Hijri (Jalali) calendar (`course_schedule.json`).
  - Automatically links uploaded recordings to matching course sessions and supports holiday cancellations, makeup sessions, and course CRUD via the Web UI.
- **Dual Transcription Engines**
  - **Cloud Multimodal (`api_transcribe.py`)**: Uses Google Gemini models (`gemini-3.8-flash` by default, plus `3.6-flash`, `3-flash-preview`, `3.5-flash-lite`, `3.1-flash-lite`, `4-hydrogen`, `2.5-flash-lite`) with FFmpeg audio conditioning, 15-minute chunking, optional `--polish` academic formatting, and asynchronous `--batch` jobs.
  - **Local Offline (`transcribe.py`)**: Runs OpenAI Whisper (`large-v3-turbo` or `large-v3`) locally on CPU with anti-hallucination heuristics and an optional `--enhance` 100 Hz–8 kHz vocal bandpass filter.
- **Self-Improving Phonetic Memory (`bootstrap_lexicon.py`, `lexicon_memory.json`)**
  - Learns professor-specific phonetic slips and technical terms over the semester so future transcriptions automatically apply past corrections.
- **Fail-Closed Geo-Guard (`geo_guard.py`)**
  - Verifies your outbound IPv4 address before any Gemini API call and aborts immediately if a VPN/proxy drops or an Iranian IP is detected.
- **Study Note Polisher (`polish_notes.py`)**
  - Prepares clean, token-optimized study prompts and copies them directly to the Windows clipboard (`--clip`) for NotebookLM, Claude, or ChatGPT.

---

## Prerequisites

1. **Python 3.10+**
2. **FFmpeg** installed and available on your system `PATH` (used for audio filtering, loudness normalization, and chunking).
3. **Google Gemini API Key** (required for cloud transcription in `api_transcribe.py` and the Web UI Batch Hub).
4. *(Optional, for offline local mode only)*: `openai-whisper` and `torch`, plus Whisper `.pt` model files (`large-v3-turbo.pt` or `large-v3.pt`) placed in `whisper_models/`.

---

## Quick Start

### 1. Clone and install dependencies

```powershell
git clone <your-repo-url>
cd uni-transcript
python -m venv env
.\env\Scripts\Activate.ps1
pip install -r requirements.txt
```

*(On Linux/macOS, activate with `source env/bin/activate`.)*

### 2. Set your Gemini API key (for Cloud Transcription)

In PowerShell:

```powershell
$env:GEMINI_API_KEY = "your-gemini-api-key"
```

In Bash:

```bash
export GEMINI_API_KEY="your-gemini-api-key"
```

### 3. Launch the Control Center

```powershell
python run_dashboard.py
```

When the server starts, it prints:
- **Laptop URL**: `http://localhost:8000`
- **Mobile Wi-Fi URL** and an **ASCII QR code** to scan from your phone (on the same Wi-Fi network)
- **Security PIN**: Printed in the terminal (defaults to `123456` on first run, saved in `.web_auth.json`)

Open `http://localhost:8000` in your browser, enter the PIN, and you are ready to manage courses, upload or record audio, and launch transcription jobs.

---

## Usage Workflows

### Option A: Web Dashboard + Mobile Recording (Recommended)

1. Start `python run_dashboard.py` on your laptop.
2. Scan the QR code with your phone to open `/mobile`, log in with your PIN, and record a lecture or upload an existing `.m4a`/`.mp3`/`.wav` file.
3. In the **Schedule** or **Voice** tab, link the recording to its Jalali course session.
4. Open the **Cloud Batch** tab, select your model (e.g., `Gemini 3.8 Flash`), and submit the transcription job.
5. View completed transcripts and jump to exact timestamps directly in the **Transcripts** tab.

### Option B: Cloud Transcription CLI (`api_transcribe.py`)

```powershell
# Test local FFmpeg chunking and pipeline logic without making API calls
python api_transcribe.py Voice/lecture.m4a --dry-run

# Transcribe a single recording with a course preset (auto, power, machines, fem, general)
python api_transcribe.py Voice/lecture.m4a -c power

# Enable Stage 2 academic structuring & math formatting
python api_transcribe.py Voice/lecture.m4a -c power --polish

# Transcribe an entire folder asynchronously using Gemini Batch API
python api_transcribe.py Voice/ --batch --detach

# Check and download completed batch jobs later
python api_transcribe.py --check-batch
```

Useful cache flags: `--sync-cache`, `--prune-cache`, `--clean-cache`.

### Option C: Offline Local Transcription (`transcribe.py`)

If you are offline or prefer local CPU inference (requires `whisper` + `torch` and `.pt` checkpoints in `whisper_models/`):

```powershell
python transcribe.py Voice/lecture.m4a --course power --enhance
```

Common options: `--model turbo|v3`, `--threads 6`, `--beam 1`, `--force`.

### Option D: Polish Notes for NotebookLM / Obsidian (`polish_notes.py`)

```powershell
# Copy a study-ready prompt + transcript to the Windows clipboard
python polish_notes.py output/<stem>/<stem>_study.md --clip

# Or polish directly via Gemini API
python polish_notes.py output/<stem>/<stem>_study.md --api gemini
```

---

## Output Files

Every transcribed lecture is saved in its own folder under `output/<stem>/` (keeping `Voice/` clean):

```text
output/<stem>/
├── <stem>_study.md    # Structured Markdown note with YAML frontmatter & 3-minute anchors
├── <stem>_lines.txt   # Granular line-by-line timestamped transcript
└── <stem>.srt         # Synchronized subtitle file for audio/video review
```

---

## Course Presets & Customization

Built-in vocabulary presets cover:
- `power` — Power Electronics I
- `machines` — Generalized Theory of Electrical Machines
- `fem` — Finite Element Methods in Electrical Engineering
- `general` — General Electrical Engineering & Control

To customize your semester dates, courses, instructors, and weekly slots, edit `course_schedule.json` directly or manage them from the **Schedule / Courses** section of the Web UI.

To change your login PIN, update `"pin"` in `.web_auth.json` and restart `run_dashboard.py`.

---

## Project Structure

| File / Folder | Purpose |
| --- | --- |
| `run_dashboard.py` | Prints local/mobile URLs, QR code, and PIN, then starts `server.py` on port `8000`. |
| `server.py` | FastAPI backend for auth, chunked uploads, Jalali schedule, batch jobs, and transcripts. |
| `api_transcribe.py` | Cloud multimodal transcription pipeline (FFmpeg Stage 0, Gemini STT, optional polish, batch mode). |
| `transcribe.py` | Offline CPU Whisper transcriber with anti-hallucination heuristics. |
| `course_schedule.py` / `jalali_utils.py` | Jalali semester session generator, audio-to-session linking, and cancellation overrides. |
| `course_schedule.json` | Semester dates, course definitions, weekly time slots, and session overrides. |
| `bootstrap_lexicon.py` / `lexicon_memory.json` | Persian text normalization and self-improving phonetic correction memory. |
| `geo_guard.py` | Fail-closed IPv4 geo-location check before outbound Gemini API requests. |
| `polish_notes.py` | Study note formatter and clipboard/Gemini prompt helper. |
| `static/` | Web Control Center (`index.html`, `app.js`, `style.css`) and Mobile UI (`mobile.html`, `mobile.js`, `mobile.css`, `upload_manager.js`). |
| `Voice/` | Default directory for raw/uploaded classroom audio recordings (git-ignored). |
| `output/` | Generated study notes, timestamped logs, and `.srt` subtitles (git-ignored). |

---

## Troubleshooting

- **`GeoCheckFailedException` or `IranianIPBlockedException`**: Make sure your VPN/proxy is active and routing IPv4 traffic before running `api_transcribe.py` or submitting Cloud Batch jobs.
- **`GEMINI_API_KEY is not set`**: Export `GEMINI_API_KEY` in the same terminal session before starting `run_dashboard.py` or `api_transcribe.py`.
- **FFmpeg not found**: Verify `ffmpeg -version` works in your terminal.
- **Phone cannot open the QR code URL**: Ensure your phone and laptop are on the same Wi-Fi network and Windows Firewall allows inbound TCP on port `8000`.
