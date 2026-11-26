# Uni-Transcript: System Architecture & Study Planning Blueprint

## 1. Executive Summary

Uni-Transcript is an end-to-end academic lecture transcription, scheduling, and study intelligence pipeline engineered for university engineering students. It solves the unique challenges of bilingual Persian-English engineering lectures (specifically Power Electronics, Electrical Machine Theory, and Finite Element Methods) containing heavy code-switching, complex mathematical notation, and spontaneous whiteboard derivations.

The platform spans the entire study lifecycle:
1. Mobile audio recording in the classroom.
2. Resilient local Wi-Fi transfer and schedule organization.
3. Offline local inference (Whisper CPU) or cloud multimodal batch transcription (Gemini API).
4. Automated phonetic correction memory that learns from teacher speech patterns over the semester.
5. Rich markdown generation tailored for Obsidian and NotebookLM study workflows.

```
+---------------------------------------------------------------------------------+
|                               Classroom Audio                                   |
|   (Mobile Phone Browser / Digital Voice Recorder: 16 kHz Mono AAC/M4A)          |
+---------------------------------------------------------------------------------+
                                       |
                                       v
+---------------------------------------------------------------------------------+
|                       Local Control Center (server.py)                          |
|   - FastAPI Server (0.0.0.0:8000) with QR Code Wi-Fi Pairing                    |
|   - Jalali Timetable & Semester Session Mapping (course_schedule.py)            |
|   - Concurrent Chunked Upload Engine (upload_manager.js)                        |
|   - Geo-Guard Pre-Flight Proxy & IPv4 Leak Verifier (geo_guard.py)              |
+---------------------------------------------------------------------------------+
         |                                                      |
         v [Local Route]                                        v [Cloud Route]
+----------------------------------+   +------------------------------------------+
|  Local Engine (transcribe.py)    |   |  Cloud Multimodal (api_transcribe.py)    |
|  - Intel Core i7-6700HQ (6 Th.)  |   |  - Stage 0: 100-8000 Hz Bandpass & Cut   |
|  - large-v3-turbo (CPU INT8/FP32)|   |  - Stage 1: Gemini 3.8 Flash Audio STT   |
|  - Anti-Hallucination Heuristics |   |  - Stage 2: LaTeX & Topical Structuring  |
|  - 3-Minute Study Chunking       |   |  - Stage 3: Closed-Loop Lexicon Auditing |
+----------------------------------+   +------------------------------------------+
         |                                                      |
         +--------------------------+---------------------------+
                                    |
                                    v
+---------------------------------------------------------------------------------+
|                           Study Outputs & Ingestion                             |
|   - <stem>_study.md (Obsidian Study Note with Frontmatter & Callouts)           |
|   - <stem>_lines.txt (Granular Timestamped Transcript for Search)               |
|   - <stem>.srt (Synchronized Video/Audio Subtitles for VLC Review)              |
|   - polish_notes.py (Obsidian/NotebookLM Study Formatter & Clipboard Ingestion) |
+---------------------------------------------------------------------------------+
```

---

## 2. Core Functional Subsystems

The project consists of seven modular subsystems working together:

### Subsystem 1: Classroom Ingress & Mobile Interface (`mobile.html`, `mobile.js`)
* **Live In-Browser Recording:** Uses the browser MediaRecorder API to record lectures directly on any smartphone without third-party app installations.
* **Touch-First Mobile Ergonomics:** Features bottom-sheet modals, fixed bottom navigation, and RTL typography.
* **Instant Pairing via QR Code:** Running `run_dashboard.py` prints an ASCII QR code in the terminal with the computer's local Wi-Fi IP and temporary security PIN for immediate connection.

### Subsystem 2: Non-Blocking Concurrent Upload Engine (`upload_manager.js`)
* **Chunked File Slicing:** Uploads large audio files (100+ MB) in robust 5 MB chunks, surviving spotty campus Wi-Fi interruptions.
* **Background Worker Pool:** Concurrently transfers up to 2-3 files in parallel while queuing remaining recordings.
* **Floating Notification Drawer:** Unblocks the user interface immediately upon file drop, tracking transfer speed, progress percentage, and time-to-completion in a persistent floating drawer.

### Subsystem 3: Academic Timetable & Jalali Calendar (`course_schedule.py`, `jalali_utils.py`)
* **Semester Session Engine:** Models the entire university semester (e.g., Mehr to Dey 1405-1406) mapped onto the Persian Solar Hijri (Jalali) calendar.
* **Automatic Session Matching:** Detects recording timestamps and links them to exact course slots (e.g., "Session 14 - Power Electronics I, Monday 14:00-16:00").
* **Cancellation & Attendance Tracking:** Allows toggling holiday cancellations, rescheduling makeup sessions, and safely recycling orphaned audio files.

### Subsystem 4: Local Offline Transcriber (`transcribe.py`)
* **Hardware-Tailored Execution:** Specially configured for Skylake Intel Core i7-6700HQ (6 CPU threads, 24 GB DDR4 RAM). It deliberately bypasses the onboard GPU (GTX 960M 4GB) to prevent CUDA Out-Of-Memory crashes and latency penalties.
* **Deterministic Decoding:** Enforces greedy single-pass decoding (`temperature=0.0`, `beam_size=1`, `condition_on_previous_text=False`) to completely eliminate 20-minute CPU retry stalls during professor pauses.
* **5-Stage Anti-Hallucination Heuristics:** Automatically detects and purges repetitive loops, lexical collapse, room silence amplification, and whiteboard pauses (e.g., long series of zeros).
* **Static Vocal Bandpass:** Uses an FFmpeg audio filter (100 Hz to 8000 Hz) to strip HVAC and projector hum without dynamic normalization distortion.

### Subsystem 5: Cloud Multimodal Engine & Self-Improving Memory (`api_transcribe.py`, `bootstrap_lexicon.py`)
* **Stage 0 (Pre-conditioning):** Cleans, trims pauses longer than 2.5 seconds, applies EBU R128 loudness normalization, downmixes to 16 kHz mono AAC at 32 kbps (shrinking 100 MB down to 18 MB), and splits into 15 to 30-minute chunks.
* **Stage 1 (Acoustic Verbatim STT):** Transcribes audio using Google Gemini multimodal models (`gemini-3.8-flash` down to `gemini-3.1-flash-lite`). Injects previously learned teacher-specific phonetic corrections into the system prompt.
* **Stage 2 (Academic Structuring & Audit):** Normalizes conversational filler into formal textbook prose, structures formulas, and outputs a structured error audit list.
* **Stage 3 (Closed-Loop Feedback):** Automatically extracts phonetic errors and terminology confusions into `lexicon_memory.json`, ensuring the system learns and does not repeat errors in subsequent sessions.
* **Resilient Cache Management:** Manages files on Google Files API with 48-hour Time-To-Live tracking, automatic manifest persistence (`.batch_manifest.json`), and disconnected job recovery.

### Subsystem 6: Geo-Location & Outbound Protection (`geo_guard.py`)
* **Fail-Closed Iran Protection:** Google Gemini APIs restrict connections originating from Iranian IP addresses. `geo_guard.py` acts as a pre-flight circuit breaker.
* **Leak Prevention:** Verifies external IP before any request is sent, forcing IPv4 DNS resolution to prevent untunneled IPv6 leakage.
* **Instant Circuit Break:** Raises `IranianIPBlockedException` or `GeoCheckFailedException` immediately if proxy/VPN connectivity drops, protecting accounts from suspension.

### Subsystem 7: Study Note Formatter & Ingestion Helper (`polish_notes.py`)
* **Study Note Structuring:** Organizes transcripts with course-specific glossaries (Power Electronics, Machines, FEM) into structured markdown with 3-minute header anchors.
* **Obsidian & NotebookLM Optimization:** Formats callouts, theorem boxes, and derivations.
* **One-Click Clipboard Ingestion:** `--clip` argument places clean, token-optimized chunks into the Windows clipboard for instant pasting into NotebookLM, Claude, or ChatGPT.

---

## 3. High-Level Course Knowledge Modules

The repository comes pre-loaded with specialized glossaries and prompt contexts for three core graduate/undergraduate electrical engineering subjects:

| Course Key | Course Title | Representative Lexicon & Variables |
| --- | --- | --- |
| `power` | Power Electronics I | Buck, Boost, Buck-Boost, CCM, DCM, Vin, Vout, i_L(t), v_C(t), Duty Cycle D, Ts, fs, ΔIL, ΔVo, ESR, ZVS, ZCS, Line/Load Regulation, State-Space |
| `machines` | Generalized Theory of Electrical Machines | Park Transformation, Clarke Transformation, d-q axis, lambda_d, lambda_q, v_ds, v_qs, i_ds, i_qs, omega_r, omega_e, Te, L_d, L_q, MMF, EMF |
| `fem` | Finite Element Methods in EE | Maxwell Equations, div(D)=rho, curl(E)=-dB/dt, curl(H)=J, Mesh, Shape Functions N_i, Stiffness Matrix [K], Force Vector {F}, Galerkin, Dirichlet, Neumann |

---

## 4. End-to-End Workflow: From Classroom to Exam Preparation

```
   [Phase 1: Recording]
        Professor lectures in classroom
        Student records via Phone Web UI (http://192.168.x.x:8000/mobile)
                     |
                     v
   [Phase 2: Ingress & Assignment]
        Upload chunked audio via Wi-Fi to laptop
        Auto-assigned to Jalali course slot (e.g., Session 08 - Machines)
                     |
                     v
   [Phase 3: Transcription Execution]
        Option A (Local): python transcribe.py Voice/Pe1_nov3_p1.m4a --course power
        Option B (Cloud): Cloud Batch Tab in Web UI (Gemini 3.8 Flash + GeoGuard)
                     |
                     v
   [Phase 4: Output Generation]
        output/<stem>/
          ├── <stem>_study.md     (Obsidian study note with 3-min anchors)
          ├── <stem>_lines.txt    (Line-by-line timestamped log)
          └── <stem>.srt          (Subtitle file for audio player scrub)
                     |
                     v
   [Phase 5: Study & Synthesis]
        1. Open <stem>_study.md in Obsidian (linked to course MOC)
        2. Feed <stem>_study.md into NotebookLM for audio discussions & Q&A
        3. Use python polish_notes.py --clip for high-yield exam summaries
```

---

## 5. Strategic Architectural Highlights for Study Planning

1. **Dual Local / Cloud Reliability:**
   - If studying off-grid or without a reliable proxy/VPN: Run `transcribe.py` fully offline with Whisper large-v3-turbo on CPU.
   - If processing long batches before exams: Use the Cloud Batch Hub in `server.py` to transcribe hours of audio within minutes via Gemini 3.8 Flash.

2. **Self-Improving Vocabulary:**
   - As the professor introduces custom slang, shortcuts, or accent variations, `lexicon_memory.json` captures them once and applies them automatically across all subsequent lectures.

3. **Time-Anchored Verification:**
   - Every paragraph maintains timestamp markers `[HH:MM:SS - HH:MM:SS]`. When reviewing an unclear mathematical derivation in the notes, you can jump directly to that exact second in the original audio recording using the generated `.srt` subtitles or mobile audio scrub bar.

4. **NotebookLM & RAG Readiness:**
   - The generated `_study.md` files feature YAML frontmatter (`course`, `date`, `duration`, `tags`), clean paragraph splits, and zero noise hallucination, making them immediately ready as source documents for Google NotebookLM, Obsidian Dataview, or local vector search.

---

## 6. Recommendations for Next-Stage Study Planning

To maximize your study productivity with this repository, consider organizing your workflow around these three pillars:

* **Pillar 1: Semester Catch-up & Batch Transcribing:**
  - Audit all raw audio files currently in `Voice/`.
  - Link them to their respective Jalali timetable slots via the Dashboard.
  - Run batch transcription using Gemini 3.8 Flash to bring all three courses up to date.

* **Pillar 2: Obsidian Vault Integration:**
  - Create a dedicated folder for each course (`Power_Electronics/`, `Machine_Theory/`, `FEM/`) in your Obsidian vault.
  - Link `_study.md` files into a Course Map of Content (MOC).
  - Use Obsidian Dataview to track which sessions have been transcribed, reviewed, or summarized.

* **Pillar 3: Active Recall & Exam Preparation:**
  - Ingest `_study.md` files into a dedicated NotebookLM notebook per course.
  - Use NotebookLM to generate practice exam questions, summarize theoretical derivations, and cross-reference midterm problem sets against the professor's spoken hints.
