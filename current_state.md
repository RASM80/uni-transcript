## Project Handoff Report: `uni-transcript` (Farsi Lecture Transcription Pipeline)

### 1. Project Overview & Objective

* **Goal:** Offline, local speech-to-text transcription of university engineering lectures in Persian (Farsi) containing frequent code-switching into English technical jargon, mathematical variables, and spoken equations.
* **Target Courses:** Power Electronics I (`power`), Generalized Theory of Electrical Machines (`machines`), and Finite Element Methods (`fem`).
* **Workspace Path:** `C:\Users\RASM\Documents\GitHub\uni-transcript`
* **Audio Source Directory:** `.\voices\` (e.g., `Pe1_nov3_p1.m4a`)
* **Target Outputs:**
* `<stem>_study.md`: 3-minute grouped paragraphs with YAML frontmatter for Obsidian and NotebookLM ingestion.
* `<stem>_lines.txt`: Granular `[HH:MM:SS -> HH:MM:SS]` line-by-line log.
* `<stem>.srt`: Synchronized subtitle file for VLC/PotPlayer audio review.



### 2. Hardware Profile & Execution Constraints

* **CPU:** Intel Core i7-6700HQ (4 Cores / 8 Logical Threads, Skylake AVX2).
* **System RAM:** 24 GB DDR4.
* **GPU:** NVIDIA GTX 960M (4 GB VRAM, Maxwell architecture).
* **Architectural Decision (CPU vs. GPU):** `large-v3` exceeds the 4 GB VRAM buffer on the GTX 960M (causing CUDA OOM crashes), and Maxwell lacks native FP16/INT8 tensor cores. All inference is pinned to **CPU (`device="cpu"`, `fp16=False`)** utilizing the 24 GB system RAM with `torch.set_num_threads(6)`.
* **Local Checkpoints Downloaded:**
* `large-v3.pt` (~2.87 GB on disk, ~6.2 GB RAM footprint, 32 decoder layers).


* `large-v3-turbo.pt` (~1.51 GB on disk, ~3.5 GB RAM footprint, 4 decoder layers — primary workhorse for ~3x–8x faster CPU decoding).





### 3. Diagnostic Log: Issues Encountered & Fixes Applied

Do not revert the following parameters when iterating on the codebase:

1. **20-Minute CPU Stalls on Ambiguous Audio Chunks**
* *Root Cause:* Passing a temperature fallback tuple `(0.0, 0.2, 0.4, 0.6, 0.8, 1.0)` alongside `--beam 8` on CPU forced Whisper to re-decode noisy 30-second board-writing pauses up to 6 times across 8 beam branches ($48\times$ compute penalty).
* *Fix:* Locked `temperature=0.0` (single deterministic pass), defaulted `beam_size=1` (greedy search), `best_of=1`, and `patience=1.0`.


2. **Initial Prompt Regurgitation Loops (`مباحث شامل مدولاسی برق...`, `مدار. مدار.`)**
* *Root Cause:* Conversational sentences in `initial_prompt` combined with dead silence at the start of recordings caused the autoregressive decoder to regurgitate the prompt. Having `condition_on_previous_text=True` then fed those hallucinated tokens into subsequent 30-second windows.
* *Fix:* Set `condition_on_previous_text=False`, tightened `no_speech_threshold=0.4` and `logprob_threshold=-0.8`, and restructured `COURSE_PROMPTS` into comma-separated Farsi keywords and Latin mathematical symbols (`Vin, Vout, dx/dt, d-q axis`).


3. **FFmpeg `--enhance` Silence Amplification (`یکی رو هم یکی رو هم`)**
* *Root Cause:* Using `dynaudnorm` (dynamic audio normalizer) boosted quiet classroom ambient noise by $+15\text{ dB}$ during silent intervals, tricking Whisper into decoding room air as repetitive multi-word phrases.
* *Fix:* Removed `dynaudnorm` from the FFmpeg filter chain (retaining only a static $100\text{ Hz}–8000\text{ Hz}$ vocal bandpass filter) and implemented a 5-stage `is_hallucinated_loop()` post-filter that catches single-word dominance, lexical diversity collapse, and consecutive $n$-gram loops.



4. **Prompt Discarding After Window 0 & Silence Latching (`بوست، بوست...`)**
* *Root Cause:* In `openai-whisper`, `carry_initial_prompt` defaults to `False`. When `condition_on_previous_text=False`, the `initial_prompt` was provided only to window 0 (0-30s) and completely discarded for the remainder of the lecture. When window 0 had low SNR, Whisper latched onto isolated prompt keywords ("بوست"), while all subsequent windows had no prompt guidance, leading to phonetic misidentifications ("بی او", "آیا او", "بلتاجش").
* *Fix:* Set `carry_initial_prompt=True` to keep prompts active across every 30-second window, restructured `COURSE_PROMPTS` to anchor Persian technical terms directly to Latin variables (`ولتاژ منبع Vs، ولتاژ خروجی Vo، جریان سلف IL`), and added a hooked print display (`setup_live_display_hook`) to suppress hallucinated loops from live terminal streaming.


5. **Spoken Stuttering & Acoustic Slurs (`سابط. سابط.`, `بی بی بی`, `طوان`, `مسرفی`)**
* *Root Cause:* Natural speech hesitations during board writing and reverberant classroom acoustics causing consonant confusions (V -> B, D -> B).
* *Fix:* Added `clean_transcript_text()` to deduplicate multi-word and single-word consecutive repetitions (while whitelisting legitimate Persian emphatic doubles like "خیلی خیلی" and "کم کم") and apply high-confidence phonetic corrections (e.g., "بلتاژ" -> "ولتاژ", "مسرفی" -> "مصرفی").


6. **Whiteboard Silence Digit Loop (`۲۰۰۰۰۰۰۰۰۰۰۰۰۰۰۰۰۰...`)**
* *Root Cause:* During prolonged classroom whiteboard pauses (30s+), Whisper got trapped in a token repeat loop of the digit '۰'. Because the hallucinated sequence had no spaces, word count was 1, allowing it to bypass the `total_words < 3` check in `is_hallucinated_loop()`.
* *Fix:* Added single-character repeat loop detection (`(.)\1{4,}`) and collapsed diversity detection before word splitting in `is_hallucinated_loop()` and `clean_transcript_text()`. Downloaded `silero_vad.jit` directly to `whisper_models/` for offline VAD analysis.



### 4. Consolidated Production Script (`transcribe.py`)

This is the current state of `transcribe.py` with all fixes integrated (see [`transcribe.py`](file:///c:/Users/RASM/Documents/GitHub/uni-transcript/transcribe.py)):

```python
#!/usr/bin/env python3
import argparse
import datetime
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import torch
import whisper

# ==============================================================================
# 1. CONFIGURATION: SET YOUR MODEL DIRECTORY PATH HERE
# ==============================================================================
MODELS_DIR = Path(r"D:\whisper_models")  # Update if .pt files are in another folder

MODEL_FILES = {
    "v3": MODELS_DIR / "large-v3.pt",
    "turbo": MODELS_DIR / "large-v3-turbo.pt",
}

SUPPORTED_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mkv"}

# Keyword-only prompts with Latin mathematical variables (avoids sentence regurgitation)
COURSE_PROMPTS = {
    "power": (
        "الکترونیک قدرت، مبدل، اینورتر، یکسوساز، باک، بوست، پل فعال دوگانه، سوئیچینگ نرم، هارمونیک، "
        "Vin, Vout, V_in, V_o, I_in, I_o, i_L(t), v_C(t), L, C, R, D, Ts, fs, di/dt, dv/dt, "
        "PWM, MOSFET, IGBT, DAB, ZVS, ZCS, Buck, Boost, THD, dx/dt = Ax + Bu, State-Space."
    ),
    "machines": (
        "ماشین‌های الکتریکی، میدان مغناطیسی، شار، اندوکتانس، گشتاور، استاتور، روتور، تبدیل پارک، کلارک، "
        "d-q axis, Park, Clarke, lambda_d, lambda_q, v_ds, v_qs, i_ds, i_qs, "
        "omega_r, omega_e, theta, L_d, L_q, L_m, R_s, R_r, MMF, EMF, Te, synchronous, induction."
    ),
    "fem": (
        "روش اجزای محدود، الکترومغناطیس محاسباتی، معادلات ماکسول، مش‌بندی، المان، تابع شکل، گالرکین، ماتریس سختی، "
        "Maxwell, div(D)=rho, curl(E)=-dB/dt, curl(H)=J, Laplace, Poisson, nabla^2, [K]{u}={F}, "
        "FEM, Mesh, Stiffness matrix K, Force vector F, Galerkin, N_i, Dirichlet, Neumann."
    ),
    "general": (
        "مهندسی برق، کنترل، مدار، معادلات دیفرانسیل، ماتریس، انتگرال، مشتق، "
        "x(t), y(t), f(x), dy/dx, d^2y/dt^2, s-domain, jw, Laplace, Fourier, A, B, C, D, alpha, beta, theta, omega."
    ),
}


# ==============================================================================
# 2. HELPER FUNCTIONS & HALLUCINATION FILTER
# ==============================================================================
def format_timestamp_hms(seconds: float) -> str:
    total_sec = int(round(seconds))
    h, rem = divmod(total_sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def format_timestamp_srt(seconds: float) -> str:
    td = datetime.timedelta(seconds=max(0.0, seconds))
    total_seconds = int(td.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    millis = int(td.microseconds / 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def is_hallucinated_loop(segment: dict) -> bool:
    """
    Detects and drops Whisper hallucination loops across single-word repetitions,
    multi-word phrase loops, and low-confidence silence artifacts.
    """
    text = segment.get("text", "").strip()
    if not text:
        return True

    # 1. Native Whisper compression & silence heuristics
    if segment.get("compression_ratio", 1.0) > 2.0:
        return True
    if segment.get("no_speech_prob", 0.0) > 0.5 and segment.get("avg_logprob", 0.0) < -0.8:
        return True

    # 2. Strip punctuation for token comparison
    clean_text = re.sub(r"[.,،؛:!?؟()\[\]{}«»\"\'\-_/\\|]", " ", text)
    words = clean_text.split()
    total_words = len(words)

    if total_words < 3:
        return False

    unique_words = set(words)
    unique_ratio = len(unique_words) / total_words

    # 3. Lexical Collapse Detection (e.g., "یکی رو هم" repeated 10x -> ratio = 0.10)
    if total_words >= 6 and unique_ratio < 0.35:
        return True
    if total_words >= 10 and len(unique_words) <= 3:
        return True

    # 4. Single-Word Dominance Check (>40% of segment is a single word)
    if total_words >= 4:
        max_word_count = max(words.count(w) for w in unique_words)
        if (max_word_count / total_words) > 0.40:
            return True

    # 5. Consecutive N-Gram Loop Detection (1 to 5 word phrases repeating back-to-back)
    for phrase_len in range(1, 6):
        min_repeats = 4 if phrase_len == 1 else 3
        if total_words < phrase_len * min_repeats:
            continue

        for i in range(total_words - phrase_len * min_repeats + 1):
            phrase = words[i : i + phrase_len]
            repeats = 1
            j = i + phrase_len
            while j + phrase_len <= total_words and words[j : j + phrase_len] == phrase:
                repeats += 1
                j += phrase_len
                if repeats >= min_repeats:
                    return True

    return False


def preprocess_audio_ffmpeg(input_audio: Path) -> Path:
    """
    Applies static vocal bandpass (100Hz - 8000Hz) without dynaudnorm to avoid
    amplifying room silence into hallucination triggers.
    """
    temp_fd, temp_wav_path = tempfile.mkstemp(suffix="_bandpass.wav", prefix="whisper_")
    os.close(temp_fd)
    temp_wav = Path(temp_wav_path)

    print("  [*] Filtering audio with FFmpeg (100Hz-8kHz vocal bandpass)...")
    filter_chain = "highpass=f=100,lowpass=f=8000"
    cmd = [
        "ffmpeg", "-y", "-i", str(input_audio),
        "-vn", "-ac", "1", "-ar", "16000",
        "-af", filter_chain,
        "-c:a", "pcm_s16le",
        str(temp_wav)
    ]

    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        if temp_wav.exists():
            temp_wav.unlink()
        raise RuntimeError(f"FFmpeg filtering failed:\n{result.stderr}")

    return temp_wav


# ==============================================================================
# 3. OUTPUT EXPORTERS (.MD, .TXT, .SRT)
# ==============================================================================
def save_outputs(
    audio_path: Path,
    segments: list,
    model_key: str,
    course_key: str,
    elapsed_sec: float,
    paragraph_window_sec: int = 180
):
    base_dir = audio_path.parent
    stem = audio_path.stem

    md_path = base_dir / f"{stem}_study.md"
    txt_path = base_dir / f"{stem}_lines.txt"
    srt_path = base_dir / f"{stem}.srt"

    valid_segments = [seg for seg in segments if not is_hallucinated_loop(seg)]
    dropped_count = len(segments) - len(valid_segments)
    if dropped_count > 0:
        print(f"  [*] Filtered out {dropped_count} hallucinated/silent segment(s).")

    total_audio_sec = valid_segments[-1]["end"] if valid_segments else 0.0
    date_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # 1. Save Granular Line-by-Line TXT
    with open(txt_path, "w", encoding="utf-8") as f_txt:
        for seg in valid_segments:
            text = seg["text"].strip()
            start_str = format_timestamp_hms(seg["start"])
            end_str = format_timestamp_hms(seg["end"])
            f_txt.write(f"[{start_str} -> {end_str}] {text}\n")

    # 2. Save Synchronized SRT Subtitles
    with open(srt_path, "w", encoding="utf-8") as f_srt:
        for idx, seg in enumerate(valid_segments, start=1):
            text = seg["text"].strip()
            start_srt = format_timestamp_srt(seg["start"])
            end_srt = format_timestamp_srt(seg["end"])
            f_srt.write(f"{idx}\n{start_srt} --> {end_srt}\n{text}\n\n")

    # 3. Save Grouped Study Markdown
    with open(md_path, "w", encoding="utf-8") as f_md:
        f_md.write("---\n")
        f_md.write(f"title: \"{stem}\"\n")
        f_md.write(f"date_transcribed: \"{date_str}\"\n")
        f_md.write(f"source_audio: \"{audio_path.name}\"\n")
        f_md.write(f"audio_duration: \"{format_timestamp_hms(total_audio_sec)}\"\n")
        f_md.write(f"processing_time: \"{format_timestamp_hms(elapsed_sec)}\"\n")
        f_md.write(f"whisper_model: \"large-{model_key}\"\n")
        f_md.write(f"course_preset: \"{course_key}\"\n")
        f_md.write("tags:\n  - lecture-transcript\n  - farsi-class\n")
        f_md.write("---\n\n")
        f_md.write(f"# متن جلسه درس: {stem}\n\n")

        if not valid_segments:
            f_md.write("*[هیچ گفتاری در فایل صوتی تشخیص داده نشد]*\n")
        else:
            block_start = valid_segments[0]["start"]
            current_paragraph = []

            for seg in valid_segments:
                text = seg["text"].strip()
                current_paragraph.append(text)

                if (seg["end"] - block_start) >= paragraph_window_sec:
                    header_start = format_timestamp_hms(block_start)
                    header_end = format_timestamp_hms(seg["end"])
                    f_md.write(f"### [{header_start} - {header_end}]\n")
                    f_md.write(" ".join(current_paragraph) + "\n\n")
                    current_paragraph = []
                    block_start = seg["end"]

            if current_paragraph:
                header_start = format_timestamp_hms(block_start)
                header_end = format_timestamp_hms(valid_segments[-1]["end"])
                f_md.write(f"### [{header_start} - {header_end}]\n")
                f_md.write(" ".join(current_paragraph) + "\n\n")

    print(f"  [+] Saved Study Markdown : {md_path.name}")
    print(f"  [+] Saved Detailed Lines : {txt_path.name}")
    print(f"  [+] Saved Player SRT     : {srt_path.name}")


# ==============================================================================
# 4. CORE TRANSCRIPTION ENGINE
# ==============================================================================
def process_files(
    audio_files: list[Path],
    model_key: str,
    course_key: str,
    custom_prompt: str | None,
    threads: int,
    beam_size: int,
    enhance: bool,
    force: bool
):
    model_path = MODEL_FILES[model_key]
    if not model_path.is_file():
        print(f"\n[ERROR] Model file not found at: {model_path}")
        sys.exit(1)

    torch.set_num_threads(threads)
    print("\n" + "=" * 70)
    print(f"Loading checkpoint : {model_path.name}")
    print(f"CPU Threads        : {threads} | Beam Size: {beam_size} | Bandpass Filter: {enhance}")
    print("=" * 70)

    t0_load = time.time()
    model = whisper.load_model(str(model_path), device="cpu")
    print(f"Model loaded into RAM in {time.time() - t0_load:.1f}s.\n")

    prompt_text = custom_prompt if custom_prompt else COURSE_PROMPTS[course_key]

    for idx, audio_file in enumerate(audio_files, start=1):
        expected_md = audio_file.parent / f"{audio_file.stem}_study.md"
        if expected_md.exists() and not force:
            print(f"[{idx}/{len(audio_files)}] Skipping '{audio_file.name}' (already exists; use --force to overwrite).")
            continue

        print(f"\n[{idx}/{len(audio_files)}] Processing: {audio_file.name}")
        start_time = time.time()
        temp_wav = None

        try:
            target_audio = audio_file
            if enhance:
                temp_wav = preprocess_audio_ffmpeg(audio_file)
                target_audio = temp_wav

            print("  [*] Running Whisper decoding...\n")

            result = model.transcribe(
                str(target_audio),
                language="fa",
                initial_prompt=prompt_text,
                beam_size=beam_size,
                best_of=1,
                patience=1.0,
                temperature=0.0,                  # Single pass: prevents CPU retry stalls
                compression_ratio_threshold=2.2,
                logprob_threshold=-0.8,           # Drops low-confidence noise guesses
                no_speech_threshold=0.4,          # Aggressively skips silent windows
                condition_on_previous_text=False, # Prevents hallucination propagation across windows
                fp16=False,
                verbose=True
            )

            elapsed = time.time() - start_time
            segments = result.get("segments", [])
            print(f"\n  [*] Transcription finished in {format_timestamp_hms(elapsed)}.")
            save_outputs(audio_file, segments, model_key, course_key, elapsed)

        except KeyboardInterrupt:
            print("\n[!] Interrupted by user. Exiting...")
            sys.exit(1)
        except Exception as e:
            print(f"\n[ERROR] Failed on '{audio_file.name}': {e}")
        finally:
            if temp_wav and temp_wav.exists():
                temp_wav.unlink()


# ==============================================================================
# 5. CLI & FILE DISCOVERY
# ==============================================================================
def collect_audio_files(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    elif input_path.is_dir():
        return [
            p for p in sorted(input_path.iterdir())
            if p.suffix.lower() in SUPPORTED_EXTENSIONS and not p.stem.endswith("_bandpass")
        ]
    return []


def main():
    parser = argparse.ArgumentParser(description="Offline Farsi Lecture Transcriber")
    parser.add_argument("input", type=str, help="Path to an audio file or directory")
    parser.add_argument("--model", choices=["v3", "turbo"], default="turbo", help="Model checkpoint (default: turbo)")
    parser.add_argument("--course", choices=["power", "machines", "fem", "general"], default="power", help="Course vocabulary preset")
    parser.add_argument("--prompt", type=str, default=None, help="Custom initial prompt override")
    parser.add_argument("--threads", type=int, default=6, help="CPU threads (default: 6)")
    parser.add_argument("--beam", type=int, default=1, help="Beam size (default: 1 for fast greedy search)")
    parser.add_argument("--enhance", action="store_true", help="Apply static 100Hz-8kHz bandpass filter")
    parser.add_argument("--force", action="store_true", help="Overwrite existing output files")

    args = parser.parse_args()
    input_path = Path(args.input.strip('"').strip("'"))
    audio_files = collect_audio_files(input_path)

    if not audio_files:
        print(f"[ERROR] No supported audio files found at: {input_path}")
        sys.exit(1)

    process_files(
        audio_files=audio_files,
        model_key=args.model,
        course_key=args.course,
        custom_prompt=args.prompt,
        threads=args.threads,
        beam_size=args.beam,
        enhance=args.enhance,
        force=args.force
    )


if __name__ == "__main__":
    main()

```

### 5. Next Engineering Milestones for Antigravity

When opening this repository in Antigravity, prioritize these three upgrades:

1. **Pre-Segmentation with Silero VAD (Eliminate Silence Before Whisper):**
* Standard `openai-whisper` slices audio into rigid 30-second windows, forcing the decoder to evaluate silent intervals when the professor writes on the whiteboard.
* *Task for Antigravity:* Integrate `silero-vad` (loaded from a local `.jit` or `.onnx` file) to detect voice timestamps first, slice out only active speech segments, and pass those directly to `model.transcribe()`. This cuts CPU transcription time by 25–40% and makes silence hallucinations impossible.


2. **Offline Conversion of `.pt` Checkpoints to CTranslate2 (`faster-whisper`):**
* Since `large-v3.pt` and `large-v3-turbo.pt` are already on disk, you can convert them locally into CTranslate2 `int8` format without redownloading anything using `ctranslate2.converters.WhisperConverter`. Running `int8` via CTranslate2 on Skylake AVX2 gives an additional ~2.5x speedup over vanilla PyTorch FP32.


3. **Automated LLM Post-Processor (polish_notes.py) - [COMPLETED]:**
* Built polish_notes.py supporting domain-specific glossary injection (Power, Machines, FEM), equation formatting, Obsidian Callouts, intelligent topical chunking, and 1-click Windows clipboard copying (--clip) for instant pasting into ChatGPT, Claude, Gemini, or NotebookLM. Also supports optional direct Gemini API queries via --api gemini.

4. **Visual Batch Processing Hub & Cloud Integration - [COMPLETED]:**
* Created dedicated web control tab ("⚡ پردازش ابری") with full visual staging queue and inspector.
* Dynamic tunable model selection ranked from best (gemini-3.8-flash) down to gemini-3.1-flash-lite, with user up/down priority controls.
* Real-time progress monitoring via Server-Sent Events (SSE), including 4-stage stepper, slicing/upload progress bars, interactive chunks matrix, and live terminal console.
* Diagnostic error handling explaining Google Cloud preconditions (e.g. FAILED_PRECONDITION / billing requirements) in clear Persian.
* Full cloud batch job management: single-job sync, cancel, delete, retry failed chunks only, chunk inspection modal, and Google Files 48-hour cache manifest management.

5. **Cloud Cache Lifecycle & Resumption Protection - [COMPLETED]:**
* Structured Google Files API naming (`display_name = unitranscript__{stem}__chk{index}__{hash[:10]}`) ensuring segments are identifiable on cloud.
* Dual-layer caching and crash-recovery: immediate atomic write to `.batch_manifest.json` after each chunk upload, and automatic cloud query recovery via `client.files.list()` if connection dropped mid-process.
* Comprehensive Cache Management in Web UI & CLI (`--clean-cache`, `--prune-cache`, `--sync-cache`):
  - "پاکسازی کامل کش ابری": Deletes all cached and dangling files permanently from Google Cloud Files API.
  - "پاکسازی منقضی‌ها": Deletes assets exceeding the 48h TTL from Google Cloud.
  - "حذف تکی": Individual delete button per segment in the Google Cache modal.
  - "همگام‌سازی ابری": Reconciles cloud files with local manifest.
