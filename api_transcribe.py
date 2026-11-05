#!/usr/bin/env python3
"""
api_transcribe.py - Cloud-Assisted Lecture Transcription Engine

Orchestrates:
- Stage 0: Local FFmpeg vocal conditioning & 15-minute chunking (preserving true lecture clocks).
- Stage 1: Multimodal Gemini acoustic speech-to-text with prompt-injected learned corrections using modern google.genai.
- Stage 2: (Optional, disabled by default) Academic polishing & LaTeX typesetting via --polish.
- Output Organization: Dedicated, isolated per-lecture output folders under output/<stem>/ (leaves Voice/ clean).
- Safe Re-Runs: Clean re-execution with previous run archiving so transcriptions never overlap or corrupt.
- Detailed Logging: Real-time terminal output and persistent human-readable session log on disk.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from geo_guard import (
    GeoCheckFailedException,
    IranianIPBlockedException,
    verify_outbound_ip,
)

# Ensure UTF-8 console output on Windows
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

from bootstrap_lexicon import (
    MEMORY_FILE_PATH,
    atomic_save_json,
    get_default_seed_memory,
    normalize_persian_text,
)

# Model Aliases & Shortcuts
MODEL_ALIASES = {
    "lite": "gemini-3.1-flash-lite",
    "3.1-lite": "gemini-3.1-flash-lite",
    "3.1-flash-lite": "gemini-3.1-flash-lite",
    "3.6": "gemini-3.6-flash",
    "3.6-flash": "gemini-3.6-flash",
    "transcribe": "gemini-3.5-transcribe",
    "speech": "gemini-3.5-transcribe",
    "3.5-transcribe": "gemini-3.5-transcribe",
    "3.5-lite": "gemini-3.5-flash-lite",
    "3.5-flash-lite": "gemini-3.5-flash-lite",
    "3.5": "gemini-3.5-flash",
    "3.5-flash": "gemini-3.5-flash",
    "3.7": "gemini-3.7-flash",
    "3.7-flash": "gemini-3.7-flash",
    "3.8": "gemini-3.8-flash",
    "3.8-flash": "gemini-3.8-flash",
    "pro": "gemini-3.1-pro-preview",
    "3.1-pro": "gemini-3.1-pro-preview",
}

DEFAULT_MODEL = "gemini-3.1-flash-lite"

# Audio-capable models for Stage 1 (Acoustic Capture)
STAGE1_FALLBACK_POOL = [
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-transcribe",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
]

# Text-capable reasoning LLMs for optional Stage 2
STAGE2_FALLBACK_POOL = [
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-3.1-pro-preview",
]

COURSE_ALIASES = {
    "auto": "auto", "a": "auto",
    "power": "power", "p": "power",
    "machines": "machines", "m": "machines",
    "fem": "fem", "f": "fem",
    "general": "general", "g": "general",
}

SUPPORTED_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mkv"}


def detect_course_from_filename(filename: str) -> str:
    lower = filename.lower()
    if "fem" in lower or "finite" in lower:
        return "fem"
    if any(k in lower for k in ["mag", "machine", "motor", "dc", "magnetic"]):
        return "machines"
    if any(k in lower for k in ["pe", "power", "buck", "boost", "converter", "inverter"]):
        return "power"
    return "general"


def resolve_model_name(name_or_alias: str) -> str:
    cleaned = name_or_alias.strip().lower()
    if cleaned in MODEL_ALIASES:
        return MODEL_ALIASES[cleaned]
    if cleaned.startswith("models/"):
        cleaned = cleaned[7:]
    return cleaned


def resolve_course_key(course_or_alias: str, filename: Optional[str] = None) -> str:
    cleaned = course_or_alias.strip().lower()
    canonical = COURSE_ALIASES.get(cleaned, "auto")
    if canonical == "auto":
        return detect_course_from_filename(filename or "")
    return canonical


# ==============================================================================
# 0. DUAL LOGGER (CONSOLE + READABLE DISK LOG)
# ==============================================================================

class SessionLogger:
    def __init__(self, log_path: Optional[Path] = None):
        self.log_path = log_path
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "w", encoding="utf-8") as f:
                f.write(f"=== Lecture Transcription Session Log ===\n")
                f.write(f"Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"==========================================\n\n")

    def log(self, message: str, level: str = "INFO", also_console: bool = True):
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        prefix = f"[{timestamp}] [{level}] " if level != "INFO" else f"[{timestamp}] "
        formatted = f"{prefix}{message}"

        if also_console:
            print(formatted)

        if self.log_path:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(formatted + "\n")
            except Exception:
                pass

    def section(self, title: str):
        border = "=" * 80
        out = f"\n{border}\n{title}\n{border}"
        print(out)
        if self.log_path:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(out + "\n")
            except Exception:
                pass


# ==============================================================================
# 1. PROMPT TEMPLATES
# ==============================================================================

STAGE_1_SYSTEM_PROMPT = """شما یک موتور فوق‌دقیق پیاده‌سازی صوت دانشگاهی (Academic Speech-to-Text Engine) در رشته مهندسی برق هستید.
وظیفه شما گوش دادن به فایل صوتی کلاس درس و تبدیل کلمه به کلمه (Verbatim) کل گفتار استاد به متن فارسی و اصطلاحات تخصصی انگلیسی است.

### قوانین طلایی پیاده‌سازی صوت:
1. پوشش صددرصدی (بدون خلاصه‌سازی): هیچ جمله، توضیح مداری، مثال یا اثبات فرمولی را حذف یا خلاصه نکنید. هدف این مرحله ثبت کامل تمامی جملات استاد است.
2. درج زمان‌بندی (Timestamps): در ابتدای هر مبحث جدید یا هر ۲ الی ۳ دقیقه یک‌بار، زمان دقیق را به فرمت [HH:MM:SS] در ابتدای خط درج کنید.
3. نگارش صحیح متغیرها و حروف ریاضی انگلیسی:
   - زمانی که استاد نام متغیرها، حروف ریاضی، ماتریس‌ها یا اختصارات مهندسی را به انگلیسی بیان می‌کند، آن‌ها را به حروف لاتین بنویسید، نه فینگلیش یا فارسی.
   - مثال: به جای «وی این» بنویسید Vin یا V_in، به جای «دی آی به دی تی» بنویسید di/dt، به جای «دی کیو» بنویسید d-q، و به جای «پی دبلیو ام» بنویسید PWM.
4. بخش‌های ناخوانا: اگر کلمه‌ای به دلیل نویز محیط کاملاً غیرقابل تشخیص بود، چیزی از خودتان حدس نزنید و عبارت [ناخوانا - HH:MM:SS] را قرار دهید.

### بانک واژگان تخصصی این درس (Course Lexicon):
{course_lexicon}

### حافظه خطاهای اصلاح‌شده قبلی (Learned Phonetic & Letter Corrections):
در جلسات قبلی، سیستم در شنیدن برخی کلمات یا متغیرهای این استاد دچار خطاهای آوایی زیر شده است. در صورت شنیدن آواهای مشابه، فرم صحیح را بنویسید:
{learned_corrections}
"""

STAGE_2_SYSTEM_PROMPT = """شما یک استاد ارشد مهندسی برق و ویراستار متون علمی دانشگاهی هستید.
ورودی شما متن خام پیاده‌سازی‌شده از صوت کلاس درس است. شما باید دو خروجی مجزا با ترتیب مشخص زیر تولید کنید:

1. ابتدا گزارش ممیزی خطاهای تخصصی (درون تگ <ERROR_AUDIT_JSON>)
2. سپس جزوه ویرایش‌شده علمی با فرمول‌نویسی دقیق LaTeX (درون تگ <POLISHED_MARKDOWN>)

### بخش اول: ممیزی خطاها (<ERROR_AUDIT_JSON>)
متن خام ورودی را با دانش فنی مهندسی برق مقایسه کنید. هر کلمه یا اصطلاح تخصصی، نام متغیر انگلیسی، یا نام مبدل/المان که توسط موتور صوتی اشتباه شنیده شده را استخراج کنید.
قوانین اکید ممیزی:
- فقط خطاهای صوتی یا غلط‌های املایی روی واژگان تخصصی و متغیرها را گزارش کنید (مانند «مبدل باگ» به جای «مبدل باک»، «گالرکینگ» به جای «گالرکین»، «آی ال» به جای «IL»).
- از گزارش تغییرات نگارشی، زیبانویسی جملات، یا اصلاح زبان محاوره‌ای روزمره استاد به عنوان خطا اکیداً خودداری نمایید.
- خروجی این بخش باید یک آرایه JSON با کلیدهای زیر باشد:
  [
    {{
      "misheard": "واژه اشتباه در متن خام",
      "corrected": "فرم صحیح تخصصی یا متغیر لاتین",
      "type": "phonetic" | "variable" | "term",
      "reason": "توضیح کوتاه یک‌خطی"
    }}
  ]

### بخش دوم: جزوه ویرایش‌شده (<POLISHED_MARKDOWN>)
1. پالایش نگارشی بدون حذف محتوا: تپق‌ها، لکنت‌های کلامی و جملات ناتمام محاوره‌ای را به نثر روان، رسمی و علمی دانشگاهی تبدیل کنید، اما هیچ نکته فنی، مرحله اثبات یا توضیح مداری را حذف نکنید.
2. فرمول‌نویسی استاندارد LaTeX:
   - متغیرها و عبارات درون‌خطی را داخل علامت دلار قرار دهید ($V_{{in}}$, $i_L(t)$).
   - معادلات مستقل و روابط حالت را در خطوط جداگانه داخل دو علامت دلار ($$...$$) بنویسید.
3. حفظ زمان‌بندی: نشانگرهای زمانی [HH:MM:SS] را حفظ کرده و در ابتدای سرتیترها قرار دهید.

فرمت خروجی باید دقیقاً به شکل زیر باشد:
<ERROR_AUDIT_JSON>
[ ... ]
</ERROR_AUDIT_JSON>

<POLISHED_MARKDOWN>
(متن کامل جزوه دانشگاهی)
</POLISHED_MARKDOWN>
"""


# ==============================================================================
# 2. LEXICON MEMORY MANAGEMENT
# ==============================================================================

def load_lexicon_memory(memory_path: Path = MEMORY_FILE_PATH) -> dict:
    if not memory_path.exists():
        data = get_default_seed_memory()
        atomic_save_json(data, memory_path)
        return data

    try:
        with open(memory_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Warning: Failed to parse {memory_path} ({e}). Generating fresh memory.")
        data = get_default_seed_memory()
        atomic_save_json(data, memory_path)
        return data


def format_prompt_corrections(memory_data: dict, course_key: str, max_rules: int = 30) -> str:
    course_info = memory_data.get("courses", {}).get(course_key, {})
    learned = course_info.get("learned_corrections", {})
    if not learned:
        return "هیچ خطای قبلی ثبت نشده است."

    sorted_rules = sorted(
        learned.items(),
        key=lambda item: (item[1].get("count", 0), item[1].get("last_seen", "")),
        reverse=True
    )[:max_rules]

    lines = []
    for misheard, info in sorted_rules:
        corrected = info.get("corrected", "")
        lines.append(f"- هرگاه آوای «{misheard}» شنیده شد، منظور «{corrected}» است.")
    return "\n".join(lines)


def format_prompt_lexicon(memory_data: dict, course_key: str) -> str:
    course_info = memory_data.get("courses", {}).get(course_key, {})
    base_terms = course_info.get("base_lexicon", [])
    if not base_terms:
        return "اصطلاحات عمومی مهندسی برق."
    return ", ".join(base_terms)


def update_lexicon_with_audits(
    memory_path: Path,
    course_key: str,
    audit_items: list[dict],
    lecture_id: str,
    logger: Optional[SessionLogger] = None
) -> int:
    memory_data = load_lexicon_memory(memory_path)
    if course_key not in memory_data.get("courses", {}):
        memory_data["courses"][course_key] = {
            "base_lexicon": [],
            "learned_corrections": {},
            "provisional_corrections": {}
        }

    course_data = memory_data["courses"][course_key]
    learned = course_data.setdefault("learned_corrections", {})
    provisional = course_data.setdefault("provisional_corrections", {})

    today_str = datetime.date.today().isoformat()
    updated_rules = 0

    for item in audit_items:
        if not isinstance(item, dict):
            continue

        raw_misheard = item.get("misheard", "")
        raw_corrected = item.get("corrected", "")
        rule_type = item.get("type", "phonetic")

        norm_misheard = normalize_persian_text(raw_misheard)
        norm_corrected = normalize_persian_text(raw_corrected)

        if not norm_misheard or not norm_corrected or norm_misheard == norm_corrected:
            continue
        if len(norm_misheard.split()) > 5 or len(norm_corrected.split()) > 6:
            continue

        if norm_misheard in learned:
            rec = learned[norm_misheard]
            lectures = set(rec.get("lectures", []))
            if lecture_id not in lectures:
                rec["count"] = rec.get("count", 0) + 1
                lectures.add(lecture_id)
            rec["lectures"] = sorted(list(lectures))
            rec["last_seen"] = today_str
            rec["corrected"] = norm_corrected
            updated_rules += 1

        elif norm_misheard in provisional:
            rec = provisional[norm_misheard]
            lectures = set(rec.get("lectures", []))
            if lecture_id not in lectures:
                rec["count"] = rec.get("count", 0) + 1
                lectures.add(lecture_id)
            rec["lectures"] = sorted(list(lectures))
            rec["last_seen"] = today_str
            rec["corrected"] = norm_corrected

            if rec.get("count", 0) >= 2 or len(lectures) >= 2:
                rec["status"] = "active"
                learned[norm_misheard] = rec
                del provisional[norm_misheard]
                msg = f"[Memory Promotion] '{norm_misheard}' -> '{norm_corrected}' promoted to active rule"
                if logger:
                    logger.log(msg, level="MEMORY")
                else:
                    print(f"  {msg}")
            updated_rules += 1

        else:
            provisional[norm_misheard] = {
                "corrected": norm_corrected,
                "type": rule_type,
                "count": 1,
                "status": "candidate",
                "last_seen": today_str,
                "lectures": [lecture_id]
            }
            updated_rules += 1

    atomic_save_json(memory_data, memory_path)
    return updated_rules


# ==============================================================================
# 3. AUDIO PRE-PROCESSING (STAGE 0)
# ==============================================================================

def get_audio_duration_seconds(file_path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(file_path)
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def run_stage0_audio_conditioning(
    input_path: Path,
    scratch_dir: Path,
    segment_time_sec: int = 900,
    logger: Optional[SessionLogger] = None
) -> list[tuple[Path, float]]:
    scratch_dir.mkdir(parents=True, exist_ok=True)
    chunk_pattern = str(scratch_dir / "chunk_%03d.m4a")

    cmd = [
        "ffmpeg", "-y", "-i", str(input_path),
        "-vn", "-ac", "1", "-ar", "16000",
        "-af", "highpass=f=100,lowpass=f=8000",
        "-c:a", "aac", "-b:a", "32k",
        "-f", "segment", "-segment_time", str(segment_time_sec),
        chunk_pattern
    ]

    msg = f"[Stage 0] Conditioning audio into {segment_time_sec // 60}-minute slices..."
    if logger:
        logger.log(msg)
    else:
        print(msg)

    start_t = time.time()
    subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    elapsed = time.time() - start_t

    chunk_files = sorted(scratch_dir.glob("chunk_*.m4a"))
    chunks_with_durations = []
    for c in chunk_files:
        dur = get_audio_duration_seconds(c)
        chunks_with_durations.append((c, dur if dur > 0 else float(segment_time_sec)))

    done_msg = f"[Stage 0] Conditioning complete in {elapsed:.1f}s. Produced {len(chunks_with_durations)} segment(s)."
    if logger:
        logger.log(done_msg)
    else:
        print(done_msg)

    return chunks_with_durations


# ==============================================================================
# 4. MODERN GOOGLE.GENAI CLIENT INVOCATIONS
# ==============================================================================

_GENAI_CLIENT: Optional[Any] = None


def get_genai_client(api_key: Optional[str] = None) -> Any:
    global _GENAI_CLIENT
    if _GENAI_CLIENT is not None:
        return _GENAI_CLIENT

    if not HAS_GENAI:
        raise RuntimeError("google-genai package is not installed.")

    key = api_key or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY is not set.")

    _GENAI_CLIENT = genai.Client(api_key=key)
    return _GENAI_CLIENT


def extract_text_from_response(res: Any) -> str:
    """
    Robust text extractor that supports both standard text parts and
    audio_transcription parts (e.g. from gemini-3.5-transcribe).
    """
    if not res:
        return ""

    text_parts = []

    # 1. Iterate candidates and extract parts directly
    if hasattr(res, "candidates") and res.candidates:
        for candidate in res.candidates:
            if hasattr(candidate, "content") and hasattr(candidate.content, "parts"):
                for part in candidate.content.parts:
                    # Case A: Standard text part
                    if hasattr(part, "text") and part.text:
                        text_parts.append(part.text)
                    # Case B: audio_transcription part (gemini-3.5-transcribe)
                    elif hasattr(part, "audio_transcription") and part.audio_transcription:
                        t = getattr(part.audio_transcription, "text", "")
                        if t:
                            text_parts.append(t)

    if text_parts:
        return "\n".join(text_parts).strip()

    # 2. Fallback to standard res.text
    try:
        if hasattr(res, "text") and res.text:
            return res.text.strip()
    except Exception:
        pass

    return ""


def upload_and_wait_active(client: Any, file_path: Path, max_retries: int = 3, logger: Optional[SessionLogger] = None):
    for attempt in range(max_retries):
        try:
            msg = f"Uploading {file_path.name} to Google Files API..."
            if logger:
                logger.log(msg)
            else:
                print(f"  {msg}")

            uploaded = client.files.upload(file=str(file_path))
            while getattr(uploaded, "state", None) and str(uploaded.state).endswith("PROCESSING"):
                time.sleep(2)
                uploaded = client.files.get(name=uploaded.name)

            if getattr(uploaded, "state", None) and str(uploaded.state).endswith("FAILED"):
                raise RuntimeError(f"Google Files API processing failed for {file_path.name}")
            return uploaded
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            wait_s = 2 ** (attempt + 1)
            warn_msg = f"Upload warning ({e}). Retrying in {wait_s}s..."
            if logger:
                logger.log(warn_msg, level="WARN")
            else:
                print(f"  {warn_msg}")
            time.sleep(wait_s)


def call_gemini_with_fallback(
    client: Any,
    contents: list[Any],
    primary_model: str,
    candidate_pool: list[str],
    stage_name: str,
    max_retries: int = 3,
    logger: Optional[SessionLogger] = None
) -> tuple[str, str]:
    primary_resolved = resolve_model_name(primary_model)
    models_to_try = [primary_resolved]
    for fb in candidate_pool:
        if fb not in models_to_try:
            models_to_try.append(fb)

    for current_model in models_to_try:
        msg_try = f"[{stage_name}] Calling '{current_model}'..."
        if logger:
            logger.log(msg_try)
        else:
            print(f"  {msg_try}")

        for attempt in range(max_retries):
            try:
                res = client.models.generate_content(model=current_model, contents=contents)
                extracted_text = extract_text_from_response(res)

                # Validate non-empty output
                if extracted_text and len(extracted_text.strip()) >= 15:
                    success_msg = f"[{stage_name}] Succeeded with '{current_model}' ({len(extracted_text)} chars, ~{len(extracted_text.split())} words)."
                    if logger:
                        logger.log(success_msg)
                    else:
                        print(f"  {success_msg}")
                    return extracted_text, current_model
                else:
                    empty_warn = f"[{stage_name}] Model '{current_model}' returned empty text. Failing over..."
                    if logger:
                        logger.log(empty_warn, level="WARN")
                    else:
                        print(f"  {empty_warn}")
                    break

            except Exception as e:
                err_str = str(e).lower()
                is_transient = (
                    "503" in err_str or
                    "unavailable" in err_str or
                    "high demand" in err_str or
                    "429" in err_str or
                    "quota" in err_str or
                    "disconnected" in err_str or
                    "timeout" in err_str
                )
                if is_transient and attempt < max_retries - 1:
                    wait_s = (2 ** attempt) * 2
                    retry_msg = f"[{stage_name}] '{current_model}' busy ({str(e)[:60]}). Waiting {wait_s}s (attempt {attempt + 1}/{max_retries})..."
                    if logger:
                        logger.log(retry_msg, level="WARN")
                    else:
                        print(f"  {retry_msg}")
                    time.sleep(wait_s)
                else:
                    fail_msg = f"[{stage_name}] Notice on '{current_model}': {str(e)[:80]}. Failing over..."
                    if logger:
                        logger.log(fail_msg, level="WARN")
                    else:
                        print(f"  {fail_msg}")
                    break

    raise RuntimeError(f"[{stage_name}] All candidate models in pool failed or returned empty text.")


def execute_stage1_chunk(
    chunk_path: Path,
    course_key: str,
    memory_data: dict,
    model_name: str = DEFAULT_MODEL,
    dry_run: bool = False,
    logger: Optional[SessionLogger] = None
) -> tuple[str, str]:
    if dry_run:
        return "[00:00:00] [Dry Run Stage 1 Transcription] متن شبیه‌سازی‌شده پیاده‌سازی صوت.", "dry-run"

    client = get_genai_client()
    prompt = STAGE_1_SYSTEM_PROMPT.format(
        course_lexicon=format_prompt_lexicon(memory_data, course_key),
        learned_corrections=format_prompt_corrections(memory_data, course_key, max_rules=30)
    )

    uploaded_file = upload_and_wait_active(client, chunk_path, logger=logger)
    try:
        active_model = resolve_model_name(model_name)
        raw_transcript, used_model = call_gemini_with_fallback(
            client=client,
            contents=[uploaded_file, prompt],
            primary_model=active_model,
            candidate_pool=STAGE1_FALLBACK_POOL,
            stage_name="Stage 1 Audio",
            logger=logger
        )
        return raw_transcript, used_model
    finally:
        try:
            client.files.delete(name=uploaded_file.name)
        except Exception:
            pass


def execute_stage2_chunk(
    raw_transcript: str,
    course_key: str,
    model_name: str = DEFAULT_MODEL,
    dry_run: bool = False,
    logger: Optional[SessionLogger] = None
) -> tuple[str, list[dict], str]:
    if dry_run:
        sample_audit = [{"misheard": "بلتاژ", "corrected": "ولتاژ", "type": "phonetic", "reason": "Acoustic slur"}]
        return "# [00:00:00] جزوه شبیه‌سازی‌شده\nاین یک نمونه متن ویرایش‌شده است.", sample_audit, "dry-run"

    if not raw_transcript or len(raw_transcript.strip()) < 15:
        warn = "[Stage 2] Raw transcript is empty or negligible. Skipping Stage 2 call."
        if logger:
            logger.log(warn, level="WARN")
        return "", [], "skipped"

    client = get_genai_client()
    prompt = STAGE_2_SYSTEM_PROMPT + f"\n\n### متن خام برای ویرایش:\n{raw_transcript}"

    active_model = resolve_model_name(model_name)
    if "transcribe" in active_model:
        active_model = DEFAULT_MODEL

    response_text, used_model = call_gemini_with_fallback(
        client=client,
        contents=[prompt],
        primary_model=active_model,
        candidate_pool=STAGE2_FALLBACK_POOL,
        stage_name="Stage 2 Polish",
        logger=logger
    )

    audit_json = []
    json_match = re.search(r"<ERROR_AUDIT_JSON>(.*?)</ERROR_AUDIT_JSON>", response_text, re.DOTALL)
    if json_match:
        raw_json_str = json_match.group(1).strip()
        try:
            parsed = json.loads(raw_json_str)
            if isinstance(parsed, list):
                audit_json = parsed
        except Exception as e:
            if logger:
                logger.log(f"Warning: Could not parse <ERROR_AUDIT_JSON> ({e})", level="WARN")

    polished_md = ""
    md_match = re.search(r"<POLISHED_MARKDOWN>(.*?)</POLISHED_MARKDOWN>", response_text, re.DOTALL)
    if md_match:
        polished_md = md_match.group(1).strip()
    else:
        polished_md = re.sub(r"<ERROR_AUDIT_JSON>.*?</ERROR_AUDIT_JSON>", "", response_text, flags=re.DOTALL).strip()

    return polished_md, audit_json, used_model


# ==============================================================================
# 4B. CLOUD BATCH PREDICTION ENGINE & MANIFEST TTL CACHING
# ==============================================================================

BATCH_MANIFEST_FILE = Path(".batch_manifest.json")
BATCH_REGISTRY_FILE = Path(".batch_registry.json")


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_batch_manifest() -> dict:
    if not BATCH_MANIFEST_FILE.exists():
        return {}
    try:
        with open(BATCH_MANIFEST_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_batch_manifest(data: dict) -> None:
    atomic_save_json(data, BATCH_MANIFEST_FILE)


def load_batch_registry() -> dict:
    if not BATCH_REGISTRY_FILE.exists():
        return {"batch_jobs": {}}
    try:
        with open(BATCH_REGISTRY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"batch_jobs": {}}


def save_batch_registry(data: dict) -> None:
    atomic_save_json(data, BATCH_REGISTRY_FILE)


def upload_with_ttl_manifest(
    client: Any,
    file_path: Path,
    max_retries: int = 3,
    logger: Optional[SessionLogger] = None
) -> Any:
    """
    Uploads audio chunk with 48h TTL caching. If chunk hash exists and remaining TTL > 4h,
    reuses the Google Files API asset to avoid duplicate uploads.
    """
    manifest = load_batch_manifest()
    file_hash = compute_file_sha256(file_path)
    now_ts = time.time()

    if file_hash in manifest:
        cached = manifest[file_hash]
        expires_at = cached.get("expires_at", 0)
        file_name = cached.get("google_file_name")
        # Proactively re-upload if less than 4 hours remaining (14,400s)
        if (expires_at - now_ts) > 14400 and file_name:
            try:
                existing = client.files.get(name=file_name)
                msg = f"Reusing cached Google Files API asset for {file_path.name} (TTL remaining: {int((expires_at - now_ts)/3600)}h)"
                if logger:
                    logger.log(msg)
                else:
                    print(f"  {msg}")
                return existing
            except Exception:
                pass

    uploaded = upload_and_wait_active(client, file_path, max_retries=max_retries, logger=logger)
    manifest[file_hash] = {
        "google_file_name": uploaded.name,
        "google_file_uri": getattr(uploaded, "uri", ""),
        "local_path": str(file_path),
        "uploaded_at": now_ts,
        "expires_at": now_ts + (48 * 3600)  # 48h TTL
    }
    save_batch_manifest(manifest)
    return uploaded


def submit_batch_pipeline(
    audio_files: list[Path],
    course_key: str = "auto",
    model_name: str = DEFAULT_MODEL,
    segment_time_sec: int = 900,
    output_root: str = "output",
    detach: bool = False,
    dry_run: bool = False,
    logger: Optional[SessionLogger] = None
) -> dict:
    """
    Prepares chunks for all audio files, uploads them with TTL checks,
    and submits an asynchronous Gemini Cloud Batch job.
    """
    if not dry_run:
        verify_outbound_ip()
        client = get_genai_client()
    else:
        client = None

    active_model = resolve_model_name(model_name)
    base_output_dir = Path(output_root).resolve()
    memory_data = load_lexicon_memory(MEMORY_FILE_PATH)

    batch_requests = []
    job_item_manifest = []

    print(f"\n[Batch Engine] Preparing chunks for {len(audio_files)} lecture(s)...")

    for audio_path in audio_files:
        audio_path = Path(audio_path).resolve()
        stem = audio_path.stem
        course_resolved = resolve_course_key(course_key, filename=audio_path.name)
        lecture_dir, scratch_dir = prepare_output_directory(stem, base_output_dir, resume=False)

        chunks_with_durations = run_stage0_audio_conditioning(
            audio_path, scratch_dir, segment_time_sec, logger=logger
        )

        prompt = STAGE_1_SYSTEM_PROMPT.format(
            course_lexicon=format_prompt_lexicon(memory_data, course_resolved),
            learned_corrections=format_prompt_corrections(memory_data, course_resolved, max_rules=30)
        )

        cumulative_offset = 0.0
        for idx, (chunk_file, duration) in enumerate(chunks_with_durations):
            custom_id = f"{stem}__chk{idx:03d}"

            if not dry_run:
                uploaded = upload_with_ttl_manifest(client, chunk_file, logger=logger)
                req = types.InlinedRequest(
                    contents=[prompt, uploaded],
                    metadata={
                        "custom_id": custom_id,
                        "stem": stem,
                        "chunk_index": str(idx),
                        "offset": str(cumulative_offset),
                        "duration": str(duration),
                        "course": course_resolved
                    }
                )
                batch_requests.append(req)

            job_item_manifest.append({
                "custom_id": custom_id,
                "stem": stem,
                "chunk_index": idx,
                "offset": cumulative_offset,
                "duration": duration,
                "course": course_resolved
            })
            cumulative_offset += duration

    now_iso = datetime.datetime.now().isoformat()
    if dry_run:
        job_id = f"mock_batch_{int(time.time())}"
        initial_state = "JOB_STATE_PENDING"
    else:
        print(f"[Batch Engine] Submitting {len(batch_requests)} chunk(s) to Gemini Cloud Batch ({active_model})...")
        batch_job = client.batches.create(
            model=active_model,
            src=batch_requests
        )
        job_id = str(batch_job.name)
        initial_state = str(getattr(batch_job, "state", "JOB_STATE_PENDING"))

    registry = load_batch_registry()
    registry["batch_jobs"][job_id] = {
        "job_id": job_id,
        "model": active_model,
        "created_at": now_iso,
        "state": initial_state,
        "items": job_item_manifest,
        "stems": list({item["stem"] for item in job_item_manifest})
    }
    save_batch_registry(registry)

    print(f"\n{'='*70}")
    print(f"[Batch Created] Job ID: {job_id}")
    print(f"State: {initial_state} | Total Chunks: {len(job_item_manifest)}")
    print(f"Registered in: {BATCH_REGISTRY_FILE}")
    print(f"{'='*70}\n")

    result = {
        "job_id": job_id,
        "state": initial_state,
        "total_chunks": len(job_item_manifest),
        "stems": list({item["stem"] for item in job_item_manifest})
    }

    if detach:
        print("Disconnected Mode: Batch job submitted. You may close the terminal.")
        print(f"Re-check status anytime via: python api_transcribe.py --check-batch {job_id}\n")
        return result

    print("Waiting for batch job completion (polling every 20s, Press Ctrl+C to detach)...")
    try:
        while True:
            time.sleep(20)
            sync_res = sync_batch_status(specific_job_id=job_id, output_root=output_root, dry_run=dry_run, logger=logger)
            status = sync_res.get("jobs", {}).get(job_id, {}).get("state", "")
            if status in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "SUCCEEDED"):
                break
    except KeyboardInterrupt:
        print(f"\nDetached by user. Job '{job_id}' continues running in Google Cloud.")
        print(f"Check status anytime via: python api_transcribe.py --check-batch {job_id}")

    return result


def sync_batch_status(
    specific_job_id: Optional[str] = None,
    output_root: str = "output",
    dry_run: bool = False,
    logger: Optional[SessionLogger] = None
) -> dict:
    """
    Checks status of pending batch jobs, downloads completed transcripts,
    applies timestamp offsets, and writes raw transcripts and subtitles into output/<stem>/.
    """
    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    if not jobs:
        print("[Batch Sync] No registered batch jobs found.")
        return {"status": "empty", "jobs": {}}

    if not dry_run:
        verify_outbound_ip()
        client = get_genai_client()
    else:
        client = None

    base_output_dir = Path(output_root).resolve()
    target_job_ids = [specific_job_id] if (specific_job_id and specific_job_id != "ALL") else list(jobs.keys())
    synced_jobs = {}

    for jid in target_job_ids:
        if jid not in jobs:
            continue
        job_record = jobs[jid]
        current_state = job_record.get("state", "")
        if current_state in ("JOB_STATE_SUCCEEDED", "SUCCEEDED") and specific_job_id is None:
            continue

        print(f"[Batch Sync] Checking job '{jid}'...")
        if dry_run or jid.startswith("mock_"):
            new_state = "JOB_STATE_SUCCEEDED"
            dest = None
        else:
            try:
                remote_job = client.batches.get(name=jid)
                new_state = str(remote_job.state)
                dest = getattr(remote_job, "dest", None)
            except Exception as e:
                print(f"  Warning: Failed to query job '{jid}': {e}")
                continue

        job_record["state"] = new_state
        job_record["updated_at"] = datetime.datetime.now().isoformat()
        print(f"  State: {new_state}")

        if "SUCCEEDED" in new_state:
            print(f"  Job '{jid}' succeeded! Assembling lecture deliverables...")
            extracted_by_id = {}
            if dry_run or not dest:
                for item in job_record.get("items", []):
                    cid = item["custom_id"]
                    extracted_by_id[cid] = f"[00:00:00] [Dry-Run Mock Batch Output] متن تست پیاده‌سازی دسته‌ای."
            else:
                inlined_responses = getattr(dest, "inlined_responses", [])
                for ir in inlined_responses:
                    resp = getattr(ir, "response", None)
                    meta = getattr(ir, "metadata", {}) or {}
                    cid = meta.get("custom_id")
                    if not cid and hasattr(resp, "custom_id"):
                        cid = resp.custom_id
                    txt = extract_text_from_response(resp)
                    if cid and txt:
                        extracted_by_id[cid] = txt

            stem_chunks = {}
            for item in job_record.get("items", []):
                s = item["stem"]
                stem_chunks.setdefault(s, []).append(item)

            for s, items in stem_chunks.items():
                items.sort(key=lambda x: x["chunk_index"])
                lecture_dir = base_output_dir / s
                lecture_dir.mkdir(parents=True, exist_ok=True)

                raw_chunks_accum = []
                chunk_timings_for_srt = []
                total_duration = 0.0
                course_val = items[0].get("course", "power")

                for it in items:
                    cid = it["custom_id"]
                    chunk_text = extracted_by_id.get(cid, "[00:00:00] [متن این بخش دریافت نشد]")
                    offset = float(it["offset"])
                    dur = float(it["duration"])

                    adj_text = offset_timestamps_in_text(chunk_text, offset)
                    raw_chunks_accum.append(adj_text)
                    chunk_timings_for_srt.append((adj_text, offset, dur))
                    total_duration += dur

                out_raw_txt = lecture_dir / f"{s}_raw.txt"
                frontmatter = build_obsidian_frontmatter(s, course_val, datetime.date.today().isoformat(), total_duration)
                with open(out_raw_txt, "w", encoding="utf-8") as f:
                    f.write(frontmatter)
                    f.write("\n\n".join(raw_chunks_accum))

                out_srt = lecture_dir / f"{s}.srt"
                srt_content = build_srt_from_transcripts(chunk_timings_for_srt)
                with open(out_srt, "w", encoding="utf-8") as f:
                    f.write(srt_content)

                shutil.rmtree(str(lecture_dir / ".scratch"), ignore_errors=True)
                print(f"  [Deliverable] Saved: {out_raw_txt}")

        synced_jobs[jid] = {"state": new_state, "updated": True}

    save_batch_registry(registry)
    return {"status": "ok", "jobs": synced_jobs}


# ==============================================================================
# 5. TIMESTAMP ADJUSTMENTS & FINAL ASSEMBLY
# ==============================================================================

def format_timestamp_hms(seconds: float) -> str:
    total_sec = max(0, int(round(seconds)))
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


def parse_hms_to_seconds(hms_str: str) -> float:
    parts = hms_str.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    elif len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return 0.0


def offset_timestamps_in_text(text: str, offset_seconds: float) -> str:
    if offset_seconds <= 0:
        return text

    def repl(m):
        t_str = m.group(1)
        orig_sec = parse_hms_to_seconds(t_str)
        new_sec = orig_sec + offset_seconds
        return f"[{format_timestamp_hms(new_sec)}]"

    return re.sub(r"\[(\d{1,2}:\d{2}:\d{2})\]", repl, text)


def build_srt_from_transcripts(chunks_data: list[tuple[str, float, float]]) -> str:
    srt_entries = []
    counter = 1

    for text, start_offset, duration in chunks_data:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            line_clean = line.strip()
            if not line_clean:
                continue

            match = re.search(r"\[(\d{1,2}:\d{2}:\d{2})\]", line_clean)
            if match:
                rel_sec = parse_hms_to_seconds(match.group(1))
                line_text = re.sub(r"\[\d{1,2}:\d{2}:\d{2}\]", "", line_clean).strip()
            else:
                rel_sec = 0.0
                line_text = line_clean

            t_start = start_offset + rel_sec
            t_end = t_start + 10.0

            srt_entries.append(
                f"{counter}\n"
                f"{format_timestamp_srt(t_start)} --> {format_timestamp_srt(t_end)}\n"
                f"{line_text}\n"
            )
            counter += 1

    return "\n".join(srt_entries)


def build_obsidian_frontmatter(title: str, course_key: str, date_str: str, duration_sec: float) -> str:
    return (
        f"---\n"
        f"title: \"{title}\"\n"
        f"course: \"{course_key}\"\n"
        f"date: \"{date_str}\"\n"
        f"duration: \"{format_timestamp_hms(duration_sec)}\"\n"
        f"pipeline: \"api_two_stage_gemini\"\n"
        f"tags:\n"
        f"  - lecture_notes\n"
        f"  - engineering\n"
        f"  - {course_key}\n"
        f"---\n\n"
    )


# ==============================================================================
# 6. OUTPUT DIRECTORY & ARCHIVE MANAGEMENT
# ==============================================================================

def prepare_output_directory(stem: str, base_output_dir: Path, resume: bool = False) -> tuple[Path, Path]:
    """
    Sets up a clean, dedicated output directory under base_output_dir/<stem>/.
    If previous outputs exist and resume is False, archives previous run so files never overlap.
    Returns (lecture_output_dir, scratch_dir).
    """
    lecture_dir = base_output_dir / stem
    scratch_dir = lecture_dir / ".scratch"
    archive_dir = lecture_dir / "archive"

    lecture_dir.mkdir(parents=True, exist_ok=True)

    # Check for existing run outputs
    existing_files = [f for f in lecture_dir.glob(f"{stem}*.*") if f.is_file()]
    if existing_files and not resume:
        # Create timestamped archive for previous run
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        target_archive = archive_dir / f"run_{ts}"
        target_archive.mkdir(parents=True, exist_ok=True)
        for ef in existing_files:
            try:
                shutil.move(str(ef), str(target_archive / ef.name))
            except Exception:
                pass

        # Clear old scratch directory on fresh run
        if scratch_dir.exists():
            shutil.rmtree(str(scratch_dir), ignore_errors=True)

    scratch_dir.mkdir(parents=True, exist_ok=True)
    return lecture_dir, scratch_dir


# ==============================================================================
# 7. MAIN ORCHESTRATION PIPELINE
# ==============================================================================

def process_single_audio(
    audio_path: Path,
    course_key: str = "auto",
    model_name: str = DEFAULT_MODEL,
    segment_time_sec: int = 900,
    keep_scratch: bool = False,
    generate_srt: bool = True,
    dry_run: bool = False,
    do_polish: bool = False,
    resume: bool = False,
    output_root: str = "output",
    skip_existing: bool = False
):
    audio_path = Path(audio_path).resolve()
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    stem = audio_path.stem
    lecture_id = stem.lower()
    base_output_dir = Path(output_root).resolve()

    # Skip existing completed transcriptions if requested
    target_raw_file = base_output_dir / stem / f"{stem}_raw.txt"
    if skip_existing and target_raw_file.exists() and target_raw_file.stat().st_size > 100:
        print(f"Skipping '{audio_path.name}' (already transcribed at {target_raw_file})")
        return

    # Clean isolated per-lecture output structure
    lecture_dir, scratch_dir = prepare_output_directory(stem, base_output_dir, resume=resume)
    log_file_path = lecture_dir / f"{stem}_transcription.log"

    logger = SessionLogger(log_file_path)

    course_resolved = resolve_course_key(course_key, filename=audio_path.name)
    model_resolved = resolve_model_name(model_name)

    logger.section(f"Lecture Transcription: {audio_path.name}")
    logger.log(f"Audio Source: {audio_path}")
    logger.log(f"Output Directory: {lecture_dir}")
    logger.log(f"Course: {course_resolved} | Primary Model: {model_resolved} | Segment: {segment_time_sec}s")
    logger.log(f"Stage 2 (Academic Polish): {'ENABLED (--polish)' if do_polish else 'DISABLED (Raw Verbatim Mode)'}")
    logger.log(f"Resumption Mode: {'ENABLED (--resume)' if resume else 'FRESH RUN (Previous run archived)'}")
    logger.log(f"Session Log: {log_file_path}")

    memory_data = load_lexicon_memory(MEMORY_FILE_PATH)

    # 1. Stage 0: Audio Conditioning & Slicing
    chunks_with_durations = run_stage0_audio_conditioning(audio_path, scratch_dir, segment_time_sec, logger=logger)
    total_chunks = len(chunks_with_durations)

    raw_chunks_accum = []
    polished_chunks_accum = []
    chunk_timings_for_srt = []

    cumulative_offset = 0.0
    total_learned_in_session = 0
    chunk_execution_summary = []

    # 2. Sequential Chunk Loop
    for idx, (chunk_file, duration) in enumerate(chunks_with_durations):
        chunk_num = f"{idx:03d}"
        t_start_fmt = format_timestamp_hms(cumulative_offset)
        t_end_fmt = format_timestamp_hms(cumulative_offset + duration)

        logger.log(f"\n--- [Chunk {idx + 1}/{total_chunks}] {chunk_file.name} (Range: {t_start_fmt} -> {t_end_fmt}, Dur: {duration:.1f}s) ---")

        raw_cache = scratch_dir / f"chunk_{chunk_num}_raw.txt"
        polished_cache = scratch_dir / f"chunk_{chunk_num}_polished.md"
        audit_cache = scratch_dir / f"chunk_{chunk_num}_audit.json"

        # Checkpoint Resumption Check
        if resume and raw_cache.exists():
            logger.log(f"  [Resumption] Loading cached raw transcript for chunk {chunk_num}...")
            with open(raw_cache, "r", encoding="utf-8") as f:
                raw_text = f.read()
            s1_model = "cached"

            polished_text = ""
            s2_model = "disabled"
            audit_json = []
            if do_polish:
                if polished_cache.exists():
                    with open(polished_cache, "r", encoding="utf-8") as f:
                        polished_text = f.read()
                    s2_model = "cached"
                else:
                    polished_text, audit_json, s2_model = execute_stage2_chunk(
                        raw_text, course_resolved, model_name=model_resolved, dry_run=dry_run, logger=logger
                    )
                    with open(polished_cache, "w", encoding="utf-8") as f:
                        f.write(polished_text)
        else:
            # Stage 1: Multimodal Acoustic Capture
            raw_text, s1_model = execute_stage1_chunk(
                chunk_file, course_resolved, memory_data, model_name=model_resolved, dry_run=dry_run, logger=logger
            )
            with open(raw_cache, "w", encoding="utf-8") as f:
                f.write(raw_text)

            polished_text = ""
            s2_model = "disabled"
            audit_json = []

            # Stage 2: (Optional) Academic Polish & Audit
            if do_polish:
                polished_text, audit_json, s2_model = execute_stage2_chunk(
                    raw_text, course_resolved, model_name=model_resolved, dry_run=dry_run, logger=logger
                )
                with open(polished_cache, "w", encoding="utf-8") as f:
                    f.write(polished_text)
                with open(audit_cache, "w", encoding="utf-8") as f:
                    json.dump(audit_json, f, ensure_ascii=False, indent=2)

                learned_count = update_lexicon_with_audits(
                    MEMORY_FILE_PATH, course_resolved, audit_json, lecture_id, logger=logger
                )
                total_learned_in_session += learned_count
                memory_data = load_lexicon_memory(MEMORY_FILE_PATH)

        adjusted_raw = offset_timestamps_in_text(raw_text, cumulative_offset)
        raw_chunks_accum.append(adjusted_raw)
        chunk_timings_for_srt.append((adjusted_raw, cumulative_offset, duration))

        if do_polish:
            adjusted_polished = offset_timestamps_in_text(polished_text, cumulative_offset)
            polished_chunks_accum.append(adjusted_polished)

        chunk_execution_summary.append({
            "chunk": idx + 1,
            "range": f"{t_start_fmt} - {t_end_fmt}",
            "stage1_model": s1_model,
            "stage2_model": s2_model,
            "raw_chars": len(raw_text),
            "words": len(raw_text.split())
        })

        cumulative_offset += duration

    # 3. Final Assembly
    logger.section("Assembly & Deliverable Writing")
    out_raw_txt = lecture_dir / f"{stem}_raw.txt"
    out_srt = lecture_dir / f"{stem}.srt"
    out_study_md = lecture_dir / f"{stem}_study.md"

    date_today = datetime.date.today().isoformat()
    frontmatter = build_obsidian_frontmatter(stem, course_resolved, date_today, cumulative_offset)

    # Always write complete raw transcript with timestamps
    with open(out_raw_txt, "w", encoding="utf-8") as f:
        f.write(frontmatter)
        f.write("\n\n".join(raw_chunks_accum))
    logger.log(f"Saved Complete Raw Transcript: {out_raw_txt}")

    # Write Subtitles
    if generate_srt:
        srt_content = build_srt_from_transcripts(chunk_timings_for_srt)
        with open(out_srt, "w", encoding="utf-8") as f:
            f.write(srt_content)
        logger.log(f"Saved Subtitles: {out_srt}")

    # Write Polished Study Notes (if --polish was requested)
    if do_polish and polished_chunks_accum:
        with open(out_study_md, "w", encoding="utf-8") as f:
            f.write(frontmatter)
            f.write("\n\n".join(polished_chunks_accum))
        logger.log(f"Saved Polished Study Notes: {out_study_md}")

    # Scratch cleanup
    if not keep_scratch:
        logger.log(f"Cleaning scratch files in {scratch_dir}...")
        shutil.rmtree(str(scratch_dir), ignore_errors=True)

    # Session Summary Table
    logger.section("Transcription Session Summary")
    logger.log(f"Lecture File: {audio_path.name}")
    logger.log(f"Total Runtime: {format_timestamp_hms(cumulative_offset)}")
    logger.log(f"Output Directory: {lecture_dir}")
    if do_polish:
        logger.log(f"Vocabulary Feedback Rules Learned: {total_learned_in_session}")
    logger.log("\nChunk Breakdown:")
    logger.log(f"{'Chunk':<7} {'Time Range':<22} {'Stage 1 Model':<26} {'Words'}")
    logger.log("-" * 70)
    for c in chunk_execution_summary:
        logger.log(f"#{c['chunk']:<6} {c['range']:<22} {c['stage1_model']:<26} ~{c['words']} words")
    logger.log("-" * 70)
    logger.log(f"Session finished cleanly. Log file saved at: {log_file_path}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Two-Stage Cloud-Assisted Lecture Transcription with Closed-Loop Feedback & Batch Execution"
    )
    parser.add_argument(
        "target",
        nargs="?",
        default="Voice",
        help="Path to audio file or directory of audios (default: Voice)"
    )
    parser.add_argument(
        "-c", "--course",
        default="auto",
        help="Target course: auto (a, default), power (p), machines (m), fem (f), general (g)"
    )
    parser.add_argument(
        "-m", "--model",
        default=DEFAULT_MODEL,
        help="Primary model or alias: lite, 3.6, transcribe, 3.5, 3.8, pro (default: lite)"
    )
    parser.add_argument(
        "-s", "--segment-time",
        type=int,
        default=900,
        help="Segment duration in seconds (default: 900 = 15 minutes)"
    )
    parser.add_argument(
        "-o", "--out-dir",
        default="output",
        help="Base output root directory (default: output/)"
    )
    parser.add_argument(
        "--polish",
        action="store_true",
        help="Enable Stage 2 Academic Polish & LaTeX typesetting (default: disabled, raw verbatim only)"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted run using cached scratch chunks (default: fresh run with auto-archiving)"
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip audio files that already have completed output transcriptions"
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="Submit chunks as an asynchronous Gemini Cloud Batch job"
    )
    parser.add_argument(
        "--detach",
        action="store_true",
        help="Detach immediately after batch submission without waiting for completion"
    )
    parser.add_argument(
        "--check-batch",
        nargs="?",
        const="ALL",
        default=None,
        metavar="JOB_ID",
        help="Check and reconcile pending batch jobs from Google Cloud (pass specific JOB_ID or leave blank for all)"
    )
    parser.add_argument(
        "-k", "--keep-scratch",
        action="store_true",
        help="Preserve intermediate scratch chunk files"
    )
    parser.add_argument(
        "--no-srt",
        action="store_true",
        help="Disable .srt subtitle export"
    )
    parser.add_argument(
        "-d", "--dry-run",
        action="store_true",
        help="Run pipeline with mock API responses (verifies local FFmpeg & logic)"
    )

    args = parser.parse_args()

    # Batch Status Sync Handler (can run without target file)
    if args.check_batch:
        sync_batch_status(
            specific_job_id=args.check_batch,
            output_root=args.out_dir,
            dry_run=args.dry_run
        )
        return

    # Verify Geo-Guard (Iran IP Check) and Gemini API Key
    if not args.dry_run:
        try:
            geo_info = verify_outbound_ip()
            print(f"[Geo-Guard] Outbound IP verified: {geo_info.get('country')} ({geo_info.get('ip')}) - Allowed")
        except IranianIPBlockedException as e:
            print(f"\n[GEO-GUARD BLOCKED] {e}", file=sys.stderr)
            sys.exit(2)
        except GeoCheckFailedException as e:
            print(f"\n[GEO-GUARD WARNING] {e}", file=sys.stderr)
            sys.exit(2)

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            print("ERROR: GEMINI_API_KEY environment variable is not set.", file=sys.stderr)
            sys.exit(1)
        get_genai_client(api_key=api_key)

    target_path = Path(args.target)
    if not target_path.exists():
        print(f"Error: Target path does not exist: {target_path}", file=sys.stderr)
        sys.exit(1)

    audio_files = []
    if target_path.is_file():
        if target_path.suffix.lower() in SUPPORTED_EXTENSIONS:
            audio_files.append(target_path)
    elif target_path.is_dir():
        for p in target_path.iterdir():
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
                audio_files.append(p)
        audio_files.sort()

    if not audio_files:
        print(f"No audio files found at {target_path}", file=sys.stderr)
        sys.exit(1)

    # Cloud Batch Execution Handler
    if args.batch:
        submit_batch_pipeline(
            audio_files=audio_files,
            course_key=args.course,
            model_name=args.model,
            segment_time_sec=args.segment_time,
            output_root=args.out_dir,
            detach=args.detach,
            dry_run=args.dry_run
        )
        return

    # Interactive Synchronous Chunk-by-Chunk Execution
    print(f"Discovered {len(audio_files)} lecture file(s) for processing.")
    failed_files = []
    for f in audio_files:
        try:
            process_single_audio(
                audio_path=f,
                course_key=args.course,
                model_name=args.model,
                segment_time_sec=args.segment_time,
                keep_scratch=args.keep_scratch,
                generate_srt=not args.no_srt,
                dry_run=args.dry_run,
                do_polish=args.polish,
                resume=args.resume,
                output_root=args.out_dir,
                skip_existing=args.skip_existing
            )
        except Exception as e:
            print(f"\n[ERROR] Failed processing lecture '{f.name}': {e}", file=sys.stderr)
            failed_files.append((f.name, str(e)))

    if failed_files:
        print(f"\nCompleted with {len(failed_files)} failure(s):", file=sys.stderr)
        for name, err in failed_files:
            print(f"  - {name}: {err}", file=sys.stderr)
    else:
        print(f"\nAll discovered lectures processed successfully!")


if __name__ == "__main__":
    main()
