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

# Ensure UTF-8 console output on Windows to avoid UnicodeEncodeError with Persian text
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import torch
import whisper
import whisper.transcribe

# ==============================================================================
# 1. CONFIGURATION: MODEL DIRECTORY & COURSE VOCABULARIES
# ==============================================================================
MODELS_DIR = Path(r".\whisper_models")  # Update if .pt files are in another folder

MODEL_FILES = {
    "v3": MODELS_DIR / "large-v3.pt",
    "turbo": MODELS_DIR / "large-v3-turbo.pt",
}

SUPPORTED_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mkv"}

# Context-anchored prompts pairing Persian terms with Latin variables to guide Whisper's spelling
COURSE_PROMPTS = {
    "power": (
        "درس الکترونیک قدرت، مبدل‌های سوئیچینگ، مبدل باک Buck، مبدل بوست Boost، مبدل باک-بوست Buck-Boost، "
        "یکسوساز، اینورتر، منبع تغذیه، ولتاژ منبع Vs، ولتاژ ورودی Vin، ولتاژ خروجی Vo، "
        "جریان ورودی Iin، جریان خروجی Io، جریان سلف IL، ولتاژ خازن VC، سلف L، خازن C، مقاومت بار R، "
        "دیوتی سایکل D، دوره تناوب T و Ts، فرکانس سوئیچینگ fs، ولتاژ دی‌سی DC، توان مصرفی و تغذیه منبع، "
        "ریپل جریان دلتا IL، جریان ماکزیمم IL_max و جریان مینیمم IL_min، سوئیچینگ نرم ZVS و ZCS، "
        "پل فعال دوگانه DAB، ماسفت MOSFET، آی‌جی‌بی‌تی IGBT، هارمونیک THD، "
        "معادلات دیفرانسیل و فضای حالت State-Space، مشتق di/dt و dv/dt، انتگرال، عدد ثابت."
    ),
    "machines": (
        "درس نظریه جامع ماشین‌های الکتریکی، میدان مغناطیسی، شار پیوندی، چگالی شار B، شدت میدان H، "
        "اندوکتانس سلف، گشتاور الکترومغناطیسی Te، استاتور، روتور، تبدیل پارک Park و تبدیل کلارک Clarke، "
        "محور d و محور q، متغیرهای d-q axis، شار لامبدا lambda_d و lambda_q، ولتاژها v_ds و v_qs، "
        "جریان‌ها i_ds و i_qs، سرعت زاویه‌ای روتور omega_r، سرعت سنکرون omega_e، زاویه روتور theta، "
        "اندوکتانس‌های L_d و L_q و L_m، مقاومت استاتور R_s، مقاومت روتور R_r، نیروی محرکه مغناطیسی MMF، "
        "نیروی محرکه الکتریکی EMF، ماشین سنکرون Synchronous، ماشین القایی Induction."
    ),
    "fem": (
        "درس روش اجزای محدود در مهندسی برق، الکترومغناطیس محاسباتی، معادلات ماکسول Maxwell، "
        "دیورژانس div(D)=rho، کرل curl(E)=-dB/dt و curl(H)=J، معادله لاپلاس Laplace، معادله پواسون Poisson، "
        "عملگر لاپلاسین nabla^2، مش‌بندی مثلثی و چهارضلعی Mesh، المان‌های محدود، توابع شکل N_i، "
        "روش باقیمانده وزنی و روش گالرکین Galerkin، ماتریس سختی K، بردار نیرو F، معادله ماتریسی [K]{u}={F}، "
        "شرایط مرزی دیریکله Dirichlet و شرایط مرزی نویمان Neumann، پتانسیل برداری مغناطیسی A."
    ),
    "general": (
        "مهندسی برق و کنترل، نظریه مدار، معادلات دیفرانسیل معمولی و مشتقات جزئی، ماتریس‌ها و جبر خطی، "
        "تابع تبدیل، حوزه فرکانس s-domain، حوزه زمان t، پاسخ پله، پایداری سیستم، "
        "انتگرال معین، مشتق اول dy/dx، مشتق دوم d^2y/dt^2، تبدیل لاپلاس Laplace، تبدیل فوریه Fourier، "
        "فضای حالت dx/dt = Ax + Bu و خروجی y = Cx + Du، پارامترهای alpha, beta, gamma, theta, omega."
    ),
}

# Emphatic duplicates in Persian that are grammatically legitimate in double form
WHITELIST_DOUBLES = {"کم", "خیلی", "رفته", "ذره", "تکه", "آهسته", "بسیار"}

# Common acoustic slurs in Persian engineering classroom recordings
COMMON_PHONETIC_CORRECTIONS = [
    # Voltage phonetic slurs (B/G/M/P -> V)
    (r"\b(بلتاژ|بوتاج|گلتاج|مرتاج|برتاج|ونتاج)\b", "ولتاژ"),
    (r"\b(بلتاژش|بوتاجش|گلتاجش|مرتاجش|ونتاجش)\b", "ولتاژش"),
    (r"\b(بلتاژها|بوتاج‌ها|گلتاج‌ها)\b", "ولتاژها"),
    (r"\b(بلتاژی|بوتاجی|گلتاجی)\b", "ولتاژی"),
    # Power & source
    (r"\bطوان\b", "توان"),
    (r"\bمسرفی\b", "مصرفی"),
    (r"\b(تقدیلی|تقبیلی)\b", "تغذیه"),
    (r"\bمنور\b", "منبع"),
    (r"\b(بیسی|پیسی)\b", "دی‌سی"),
    # Math & operations
    (r"\b(ماکسیمون|مکسیمون)\b", "ماکزیمم"),
    (r"\bمینون\b", "مینیمم"),
    (r"\b(مسابیر|مسابقی)\b", "مساوی"),
    (r"\bتخصیم\b", "تقسیم"),
    (r"\bحاصل ذر\b", "حاصل‌ضرب"),
    (r"\b(به لسپ|رو دست)(?=\s+(بیار|بیا|آورد))\b", "به دست"),
    (r"\bبشارش\b", "دشارژ"),
    (r"\bتمنی\b", "تأمین"),
    (r"\b(پروایی|تراحی)\b", "طراحی"),
    (r"\b(خواهن|خوازنی|خواهدن)\b", "خازن"),
    (r"\b(دیتی ساکل|یونکی ساکل)\b", "دیوتی سایکل"),
    (r"\bسابقه(?=\s*$|\s*[.،])\b", "ثابت"),
]


# ==============================================================================
# 2. HELPER FUNCTIONS & CLEANING FILTERS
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


def clean_transcript_text(text: str) -> str:
    """
    Cleans repetitive word stutters, multi-word phrase loops, and common
    acoustic speech recognition artifacts in Persian engineering lectures.
    """
    if not text or not text.strip():
        return text

    # 1. Clean multi-word phrase loops (2 to 4 words repeating consecutively)
    for phrase_len in (4, 3, 2):
        pattern = re.compile(
            r"(\b[\w\u0600-\u06FF]+(?:[،,\s]+[\w\u0600-\u06FF]+){" + str(phrase_len - 1) + r"})"
            r"(?:[،,\s]+\1\b)+",
            re.UNICODE
        )
        text = pattern.sub(r"\1", text)

    # 2. Clean single-word consecutive repetitions
        word = m.group(1)
        full_match = m.group(0)
        tokens = [t for t in re.split(r"[،,\s.]+", full_match) if t == word]
        if len(tokens) == 2 and word in WHITELIST_DOUBLES:
            return full_match
        return word

    text = re.sub(
        r"\b([\w\u0600-\u06FF]+)(?:[،,\s.]+\1\b)+",
        replace_word,
        text,
        flags=re.UNICODE
    )

    # 3. Apply high-confidence phonetic corrections
    for pattern, repl in COMMON_PHONETIC_CORRECTIONS:
        text = re.sub(pattern, repl, text)

    # 4. Collapse any abnormal character repetition (e.g. ۰۰۰۰ -> ۰)
    text = re.sub(r"(.)\1{3,}", r"\1", text)

    # 5. Clean extra spaces
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


def is_hallucinated_loop(segment: dict) -> bool:
    """
    Detects and drops Whisper hallucination loops across single-word repetitions,
    multi-word phrase loops, and low-confidence silence artifacts.
    """
    text = segment.get("text", "").strip()
    if not text:
        return True

    # 1. Native Whisper compression & silence heuristics (if present in segment)
    if segment.get("compression_ratio", 1.0) > 2.2:
        return True
    if segment.get("no_speech_prob", 0.0) > 0.5 and segment.get("avg_logprob", 0.0) < -0.8:
        return True

    # 2. Single-character repetition loops (e.g. '۲۰۰۰۰۰۰۰۰۰۰۰۰...' or '.....' or 'aaaaa')
    if re.search(r"(.)\1{4,}", text):
        return True

    # 3. Long text with collapsed character diversity (e.g., <= 2 unique characters in 12+ chars)
    stripped_nonspace = re.sub(r"\s+", "", text)
    if len(stripped_nonspace) >= 12 and len(set(stripped_nonspace)) <= 2:
        return True

    # 4. Long digit sequences without any lexical words (hallucinated numbers during silence)
    if len(stripped_nonspace) >= 10 and stripped_nonspace.isdigit():
        return True

    # 5. Strip punctuation for token comparison
    clean_text = re.sub(r"[.,،؛:!?؟()\[\]{}«»\"\'\-_/\\|]", " ", text)
    words = clean_text.split()
    total_words = len(words)

    if total_words < 3:
        return False

    unique_words = set(words)
    unique_ratio = len(unique_words) / total_words

    # 3. Lexical Collapse Detection (e.g., 'بوست' repeated 50x -> ratio = 0.02)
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


def setup_live_display_hook():
    """
    Hooks Whisper's internal segment printing so console output is clean,
    free of hallucinated loops, and cleaned of stutter repetitions in real time.
    """
    original_print = print

    def hooked_whisper_print(*args, **kwargs):
        line = args[0] if args else ""
        m = re.match(r"^\[(\d{2}:\d{2}\.\d{3})\s+-->\s+(\d{2}:\d{2}\.\d{3})\]\s+(.*)$", str(line))
        if m:
            start_str, end_str, seg_text = m.groups()
            dummy_seg = {"text": seg_text}
            if is_hallucinated_loop(dummy_seg):
                # Suppress noisy/hallucinated loops from cluttering terminal
                return
            cleaned = clean_transcript_text(seg_text)
            if cleaned:
                original_print(f"[{start_str} --> {end_str}]  {cleaned}")
        else:
            original_print(*args, **kwargs)

    whisper.transcribe.__globals__["print"] = hooked_whisper_print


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

    # Filter hallucinated loops and clean stutters/phonetic artifacts
    cleaned_segments = []
    for seg in segments:
        if is_hallucinated_loop(seg):
            continue
        clean_seg = dict(seg)
        clean_seg["text"] = clean_transcript_text(seg["text"])
        if clean_seg["text"].strip():
            cleaned_segments.append(clean_seg)

    valid_segments = cleaned_segments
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

    # Install the live segment display hook to clean console output in real time
    setup_live_display_hook()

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
                carry_initial_prompt=True,        # Retains vocabulary prompt across all 30s windows
                beam_size=beam_size,
                best_of=1,
                patience=1.0,
                temperature=0.0,                  # Single pass: prevents CPU retry stalls
                compression_ratio_threshold=2.2,
                logprob_threshold=-0.8,           # Drops low-confidence noise guesses
                no_speech_threshold=0.4,          # Aggressively skips silent windows
                condition_on_previous_text=False, # Prevents hallucination propagation across windows
                fp16=False,
                verbose=True                      # Uses hooked print to display cleaned segments live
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
