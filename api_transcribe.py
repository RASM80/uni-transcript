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
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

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

import config_loader
from bootstrap_lexicon import (
    MEMORY_FILE_PATH,
    atomic_save_json,
    get_default_seed_memory,
    normalize_persian_text,
)
from config_loader import (
    _LEXICON_MUTEX,
    build_course_aliases,
    get_course_ids,
    load_courses_config,
    load_prompts_config,
)

# Model Catalog with High-TPM (250K TPM) Models Ordered Top Flagship First
SUPPORTED_MODELS = [
    {
        "id": "gemini-3.8-flash",
        "name": "Gemini 3.8 Flash",
        "tier": "flagship",
        "badge": "پرچمدار (TPM: 250K | RPD: 20)",
        "desc": "بالاترین کیفیت پیاده‌سازی و استدلال صوتی (پیش‌فرض اول)",
        "rank": 1,
        "rpm": 5,
        "tpm": 250000,
        "rpd": 20,
    },
    {
        "id": "gemini-3.6-flash",
        "name": "Gemini 3.6 Flash",
        "tier": "high",
        "badge": "کیفیت عالی (TPM: 250K | RPD: 20)",
        "desc": "دقت استثنایی و درک پیشرفته گفتار و اصطلاحات تخصصی",
        "rank": 2,
        "rpm": 5,
        "tpm": 250000,
        "rpd": 20,
    },
    {
        "id": "gemini-3-flash-preview",
        "name": "Gemini 3 Flash",
        "tier": "preview",
        "badge": "نسل ۳ (TPM: 250K | RPD: 20)",
        "desc": "دقت آکوستیک بالا در تحلیل لهجه‌ها و اصطلاحات مهندسی",
        "rank": 3,
        "rpm": 5,
        "tpm": 250000,
        "rpd": 20,
    },
    {
        "id": "gemini-3.5-flash-lite",
        "name": "Gemini 3.5 Flash Lite",
        "tier": "high-capacity",
        "badge": "پرظرفیت (TPM: 250K | RPD: 500)",
        "desc": "ظرفیت فوق‌العاده بالا برای پیاده‌سازی تمامی قطعات بدون توقف",
        "rank": 4,
        "rpm": 15,
        "tpm": 250000,
        "rpd": 500,
    },
    {
        "id": "gemini-3.1-flash-lite",
        "name": "Gemini 3.1 Flash Lite",
        "tier": "ultra-fast",
        "badge": "فوق‌سریع (TPM: 250K | RPD: 500)",
        "desc": "سرعت بالا با سهمیه روزانه ۵۰۰ درخواست جهت پردازش‌های حجیم",
        "rank": 5,
        "rpm": 15,
        "tpm": 250000,
        "rpd": 500,
    },
    {
        "id": "gemini-4-hydrogen",
        "name": "Gemini 4 Hydrogen",
        "tier": "experimental",
        "badge": "آزمایشی (TPM: 250K | RPD: 20)",
        "desc": "نسل آزمایشی برای ارزیابی قابلیت‌های نسل بعد",
        "rank": 6,
        "rpm": 5,
        "tpm": 250000,
        "rpd": 20,
    },
    {
        "id": "gemini-2.5-flash-lite",
        "name": "Gemini 2.5 Flash Lite",
        "tier": "fallback",
        "badge": "پشتیبان (TPM: 250K | RPD: 20)",
        "desc": "مدل پشتیبان پایدار جهت موارد اضطراری",
        "rank": 7,
        "rpm": 10,
        "tpm": 250000,
        "rpd": 20,
    },
]

# Backward-compatible export alias
SUPPORTED_BATCH_MODELS = SUPPORTED_MODELS

# Model Aliases & Shortcuts
MODEL_ALIASES = {
    "lite": "gemini-3.1-flash-lite",
    "3.1-lite": "gemini-3.1-flash-lite",
    "3.1-flash-lite": "gemini-3.1-flash-lite",
    "3.6": "gemini-3.6-flash",
    "3.6-flash": "gemini-3.6-flash",
    "3": "gemini-3-flash-preview",
    "3-flash": "gemini-3-flash-preview",
    "3.5-lite": "gemini-3.5-flash-lite",
    "3.5-flash-lite": "gemini-3.5-flash-lite",
    "3.5": "gemini-3.5-flash-lite",
    "3.8": "gemini-3.8-flash",
    "3.8-flash": "gemini-3.8-flash",
    "hydrogen": "gemini-4-hydrogen",
    "4-hydrogen": "gemini-4-hydrogen",
    "2.5-lite": "gemini-2.5-flash-lite",
    "2.5-flash-lite": "gemini-2.5-flash-lite",
}

DEFAULT_MODEL = "gemini-3.8-flash"

# Audio-capable models for Stage 1 (Acoustic Capture) - High-TPM (250K) Only
STAGE1_FALLBACK_POOL = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
    "gemini-2.5-flash-lite",
]

# Text-capable reasoning LLMs for optional Stage 2
STAGE2_FALLBACK_POOL = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

COURSE_ALIASES = build_course_aliases()

SUPPORTED_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mkv", ".webm", ".opus"}


def detect_course_from_filename(filename: str) -> str:
    lower = filename.lower()
    courses_cfg = load_courses_config().get("courses", {})
    for course_id, meta in courses_cfg.items():
        keywords = meta.get("filename_keywords", [])
        if any(str(k).lower() in lower for k in keywords):
            return course_id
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
    dynamic_aliases = build_course_aliases()
    canonical = dynamic_aliases.get(cleaned, "auto")
    if canonical == "auto":
        if filename:
            try:
                from course_schedule import find_linked_course_for_audio
                linked_course = find_linked_course_for_audio(filename)
                if linked_course:
                    return linked_course
            except Exception:
                pass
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

_PROMPTS_CFG = load_prompts_config()
STAGE_1_SYSTEM_PROMPT = _PROMPTS_CFG.get("stage_1_system_prompt", "")
STAGE_2_SYSTEM_PROMPT = _PROMPTS_CFG.get("stage_2_system_prompt", "")


def get_supported_models() -> List[Dict[str, Any]]:
    """Loads active Gemini models dynamically from data/models_config.json."""
    try:
        cfg = config_loader.load_models_config()
        models = [m for m in cfg.get("models", []) if isinstance(m, dict) and m.get("enabled", True)]
        if models:
            return sorted(models, key=lambda x: int(x.get("rank", 99)))
    except Exception:
        pass
    return list(SUPPORTED_MODELS)


def get_whisper_models() -> List[Dict[str, Any]]:
    """Loads configured local Whisper models dynamically from data/models_config.json."""
    try:
        cfg = config_loader.load_models_config()
        return [m for m in cfg.get("whisper_models", []) if isinstance(m, dict) and m.get("enabled", True)]
    except Exception:
        return []


def get_stage1_system_prompt(course_key: Optional[str] = None) -> str:
    """Returns per-course custom Stage 1 prompt if set, otherwise global prompts_config.json."""
    if course_key:
        courses = load_courses_config().get("courses", {})
        entry = courses.get(str(course_key).strip().lower(), {})
        if isinstance(entry, dict) and str(entry.get("custom_stage1_prompt", "")).strip():
            return str(entry["custom_stage1_prompt"])
    cfg = load_prompts_config()
    return cfg.get("stage_1_system_prompt") or STAGE_1_SYSTEM_PROMPT


def get_stage2_system_prompt(course_key: Optional[str] = None) -> str:
    """Returns per-course custom Stage 2 prompt if set, otherwise global prompts_config.json."""
    if course_key:
        courses = load_courses_config().get("courses", {})
        entry = courses.get(str(course_key).strip().lower(), {})
        if isinstance(entry, dict) and str(entry.get("custom_stage2_prompt", "")).strip():
            return str(entry["custom_stage2_prompt"])
    cfg = load_prompts_config()
    return cfg.get("stage_2_system_prompt") or STAGE_2_SYSTEM_PROMPT


def render_stage1_prompt(course_key: str, memory_data: dict) -> str:
    """Safely renders Stage 1 system prompt without crashing on user-written curly braces."""
    tpl = get_stage1_system_prompt(course_key=course_key)
    lex_str = format_prompt_lexicon(memory_data, course_key)
    corr_str = format_prompt_corrections(memory_data, course_key, max_rules=30)
    return tpl.replace("{course_lexicon}", lex_str).replace("{learned_corrections}", corr_str)


# ==============================================================================
# 2. LEXICON MEMORY MANAGEMENT
# ==============================================================================

def load_lexicon_memory(memory_path: Optional[Path] = None) -> dict:
    resolved = memory_path if memory_path is not None else config_loader.LEXICON_MEMORY_PATH
    if not resolved.exists():
        data = get_default_seed_memory()
        atomic_save_json(data, resolved)
        return data

    try:
        with open(resolved, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Warning: Failed to parse {resolved} ({e}). Generating fresh memory.")
        data = get_default_seed_memory()
        atomic_save_json(data, resolved)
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
    memory_path: Optional[Path],
    course_key: str,
    audit_items: list[dict],
    lecture_id: str,
    logger: Optional[SessionLogger] = None
) -> int:
    resolved_path = memory_path if memory_path is not None else config_loader.LEXICON_MEMORY_PATH
    with _LEXICON_MUTEX:
        memory_data = load_lexicon_memory(resolved_path)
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

            # Language-aware normalization: apply Persian script unification only when text
            # contains Arabic/Persian script or course language is Persian/bilingual.
            has_persian_script = bool(re.search(r"[\u0600-\u06FF]", f"{raw_misheard} {raw_corrected}"))
            if has_persian_script:
                norm_misheard = normalize_persian_text(raw_misheard)
                norm_corrected = normalize_persian_text(raw_corrected)
            else:
                norm_misheard = re.sub(r"\s+", " ", str(raw_misheard or "").strip())
                norm_corrected = re.sub(r"\s+", " ", str(raw_corrected or "").strip())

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

        atomic_save_json(memory_data, resolved_path)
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
    meta_path = scratch_dir / ".chunks_meta.json"
    chunk_pattern = str(scratch_dir / "chunk_%03d.m4a")

    input_stat = input_path.stat()
    src_size = input_stat.st_size
    src_mtime = input_stat.st_mtime

    # 1. Fast cache check via metadata manifest
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if (
                meta.get("source_size") == src_size
                and meta.get("segment_time_sec") == segment_time_sec
            ):
                cached_chunks = []
                all_valid = True
                for item in meta.get("chunks", []):
                    c_path = scratch_dir / item["name"]
                    if not c_path.exists() or c_path.stat().st_size < 1024:
                        all_valid = False
                        break
                    cached_chunks.append((c_path, float(item["duration"])))
                if all_valid and cached_chunks:
                    reuse_msg = f"[Stage 0] Reusing cached audio chunks for {input_path.name} ({len(cached_chunks)} segments)."
                    if logger:
                        logger.log(reuse_msg)
                    else:
                        print(reuse_msg)
                    return cached_chunks
        except Exception:
            pass

    # 2. Check if valid chunks already exist in scratch directory
    existing_chunks = sorted(scratch_dir.glob("chunk_*.m4a"))
    if existing_chunks and all(c.stat().st_size > 1024 for c in existing_chunks):
        src_dur = get_audio_duration_seconds(input_path)
        chunks_with_durations = []
        for c in existing_chunks:
            dur = get_audio_duration_seconds(c)
            chunks_with_durations.append((c, dur if dur > 0 else float(segment_time_sec)))
        total_cached_dur = sum(d for _, d in chunks_with_durations)
        # Chunks match if within tolerance or source duration could not be probed
        if src_dur <= 0 or abs(total_cached_dur - src_dur) < 5.0:
            reuse_msg = f"[Stage 0] Reusing existing audio chunks for {input_path.name} ({len(chunks_with_durations)} segments)."
            if logger:
                logger.log(reuse_msg)
            else:
                print(reuse_msg)
            try:
                meta_path.write_text(json.dumps({
                    "source_size": src_size,
                    "source_mtime": src_mtime,
                    "segment_time_sec": segment_time_sec,
                    "chunks": [{"name": c.name, "duration": dur} for c, dur in chunks_with_durations]
                }, indent=2), encoding="utf-8")
            except Exception:
                pass
            return chunks_with_durations

    # 3. Chunks missing or outdated -> Run FFmpeg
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

    try:
        meta_path.write_text(json.dumps({
            "source_size": src_size,
            "source_mtime": src_mtime,
            "segment_time_sec": segment_time_sec,
            "chunks": [{"name": c.name, "duration": dur} for c, dur in chunks_with_durations]
        }, indent=2), encoding="utf-8")
    except Exception:
        pass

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
_GENAI_CLIENT_KEY: Optional[str] = None


def reset_genai_client() -> None:
    """Clears cached Gemini client so newly saved API keys take effect immediately."""
    global _GENAI_CLIENT, _GENAI_CLIENT_KEY
    _GENAI_CLIENT = None
    _GENAI_CLIENT_KEY = None


def get_genai_client(api_key: Optional[str] = None) -> Any:
    global _GENAI_CLIENT, _GENAI_CLIENT_KEY
    if not HAS_GENAI:
        raise RuntimeError("google-genai package is not installed.")

    key = config_loader.get_gemini_api_key(api_key)
    if not key:
        raise ValueError("GEMINI_API_KEY is not set. Configure it in Settings -> API & Engine or in .env.")

    if _GENAI_CLIENT is not None and _GENAI_CLIENT_KEY == key:
        return _GENAI_CLIENT

    http_opts = None
    if hasattr(types, "HttpOptions"):
        # Note: google.genai types.HttpOptions timeout is in milliseconds (180,000 ms = 3 minutes)
        http_opts = types.HttpOptions(timeout=180000)
    _GENAI_CLIENT = genai.Client(api_key=key, http_options=http_opts) if http_opts else genai.Client(api_key=key)
    _GENAI_CLIENT_KEY = key
    return _GENAI_CLIENT


def test_gemini_connection(api_key: Optional[str] = None) -> dict:
    """Tests connectivity and validity of a Gemini API key by listing models."""
    if not HAS_GENAI:
        return {"ok": False, "error": "google-genai package is not installed."}
    key = config_loader.get_gemini_api_key(api_key)
    if not key:
        return {"ok": False, "error": "No Gemini API key configured."}
    try:
        verify_outbound_ip()
        http_opts = types.HttpOptions(timeout=15000) if hasattr(types, "HttpOptions") else None
        client = genai.Client(api_key=key, http_options=http_opts) if http_opts else genai.Client(api_key=key)
        sample = []
        for m in client.models.list():
            name = getattr(m, "name", None)
            if name:
                sample.append(str(name).replace("models/", ""))
            if len(sample) >= 5:
                break
        return {"ok": True, "sample_models": sample}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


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


def upload_and_wait_active(
    client: Any,
    file_path: Path,
    display_name: Optional[str] = None,
    max_retries: int = 4,
    logger: Optional[SessionLogger] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
):
    for attempt in range(max_retries):
        try:
            msg = f"Uploading {file_path.name} to Google Files API"
            if display_name:
                msg += f" (as '{display_name}')..."
            else:
                msg += "..."

            if logger:
                logger.log(msg)
            else:
                print(f"  {msg}")
            if progress_callback:
                progress_callback({
                    "stage": "uploading",
                    "file_name": file_path.name,
                    "display_name": display_name,
                    "attempt": attempt + 1,
                    "max_retries": max_retries,
                    "message": f"آپلود قطعه {file_path.name} به سرورهای گوگل (تلاش {attempt + 1})..."
                })

            upload_kwargs = {"file": str(file_path)}
            if display_name:
                try:
                    upload_kwargs["config"] = types.UploadFileConfig(display_name=display_name)
                except Exception:
                    pass

            uploaded = client.files.upload(**upload_kwargs)
            while getattr(uploaded, "state", None) and str(uploaded.state).endswith("PROCESSING"):
                if progress_callback:
                    progress_callback({
                        "stage": "upload_waiting",
                        "file_name": file_path.name,
                        "display_name": display_name,
                        "message": f"بررسی وضعیت فعال‌سازی {file_path.name} در گوگل..."
                    })
                time.sleep(2)
                uploaded = client.files.get(name=uploaded.name)

            if getattr(uploaded, "state", None) and str(uploaded.state).endswith("FAILED"):
                raise RuntimeError(f"Google Files API processing failed for {file_path.name}")

            if progress_callback:
                progress_callback({
                    "stage": "upload_active",
                    "file_name": file_path.name,
                    "display_name": display_name,
                    "google_file_name": getattr(uploaded, "name", ""),
                    "message": f"قطعه {file_path.name} با موفقیت در گوگل ثبت و فعال شد."
                })
            return uploaded
        except Exception as e:
            if attempt == max_retries - 1:
                if progress_callback:
                    progress_callback({
                        "stage": "upload_failed",
                        "file_name": file_path.name,
                        "display_name": display_name,
                        "error": str(e),
                        "message": f"خطا در آپلود {file_path.name}: {e}"
                    })
                raise
            err_str = str(e).lower()
            is_net_err = "10051" in err_str or "unreachable" in err_str or "timed out" in err_str or "timeout" in err_str or "connection" in err_str
            base_wait = 2 ** (attempt + 1)
            wait_s = max(base_wait, 3.0) if is_net_err else base_wait
            warn_msg = f"Upload warning ({e}). Retrying in {wait_s}s..."
            if logger:
                logger.log(warn_msg, level="WARN")
            else:
                print(f"  {warn_msg}")
            if progress_callback:
                progress_callback({
                    "stage": "upload_retry",
                    "file_name": file_path.name,
                    "attempt": attempt + 1,
                    "wait_s": wait_s,
                    "error": str(e),
                    "message": f"تلاش مجدد آپلود {file_path.name} در {wait_s} ثانیه آینده..."
                })
            time.sleep(wait_s)


class DailyQuotaExhaustedException(Exception):
    """Raised when a Gemini model has exhausted its daily requests quota (e.g. 20 RPD)."""
    def __init__(self, model: str, message: str = ""):
        super().__init__(message or f"Daily request quota exhausted on model '{model}'.")
        self.model = model


_EXHAUSTED_DAILY_MODELS: set[str] = set()
_EXHAUSTED_DAILY_DATE: str = datetime.date.today().isoformat()
_EXHAUSTED_MUTEX = threading.Lock()


def _reset_exhausted_if_new_day() -> None:
    global _EXHAUSTED_DAILY_DATE
    today_iso = datetime.date.today().isoformat()
    if today_iso != _EXHAUSTED_DAILY_DATE:
        _EXHAUSTED_DAILY_MODELS.clear()
        _EXHAUSTED_DAILY_DATE = today_iso


def mark_model_exhausted(model: str) -> None:
    if model:
        with _EXHAUSTED_MUTEX:
            _reset_exhausted_if_new_day()
            _EXHAUSTED_DAILY_MODELS.add(resolve_model_name(model))


def is_model_exhausted(model: str) -> bool:
    if not model:
        return False
    with _EXHAUSTED_MUTEX:
        _reset_exhausted_if_new_day()
        return resolve_model_name(model) in _EXHAUSTED_DAILY_MODELS


def clear_exhausted_models() -> None:
    global _EXHAUSTED_DAILY_DATE
    with _EXHAUSTED_MUTEX:
        _EXHAUSTED_DAILY_MODELS.clear()
        _EXHAUSTED_DAILY_DATE = datetime.date.today().isoformat()


def build_ordered_model_pool(primary_model: str, candidate_pool: list[str]) -> list[str]:
    """Builds a deduplicated, priority-ordered model list starting with primary_model."""
    primary_resolved = resolve_model_name(primary_model)
    ordered = [primary_resolved]
    for fb in candidate_pool:
        resolved_fb = resolve_model_name(fb)
        if resolved_fb not in ordered:
            ordered.append(resolved_fb)
    return ordered


def call_gemini_with_fallback(
    client: Any,
    contents: list[Any],
    primary_model: str,
    candidate_pool: list[str],
    stage_name: str,
    max_retries: int = 3,
    logger: Optional[SessionLogger] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[Any] = None,
    start_index: int = 0,
    wrap_back_single_attempt: bool = True
) -> tuple[str, str]:
    if cancel_event and hasattr(cancel_event, "is_set") and cancel_event.is_set():
        raise InterruptedError("عملیات توسط کاربر لغو شد.")

    ordered_pool = build_ordered_model_pool(primary_model, candidate_pool)
    start_idx = max(0, min(int(start_index), len(ordered_pool) - 1))

    # Phase A: Forward tail from sticky cursor onward (strictly skip 429 daily-exhausted models)
    phase_a = [
        (m, max_retries, False)
        for m in ordered_pool[start_idx:]
        if not is_model_exhausted(m)
    ]

    # Phase B: Last-resort single-attempt wrap-back over skipped prefix if entire tail fails
    phase_b = []
    if wrap_back_single_attempt and start_idx > 0:
        phase_b = [
            (m, 1, True)
            for m in ordered_pool[:start_idx]
            if not is_model_exhausted(m)
        ]

    attempt_plan = phase_a + phase_b
    if not attempt_plan:
        raise DailyQuotaExhaustedException(
            ordered_pool[0],
            f"[{stage_name}] All candidate models in pool have exhausted daily quota (RPD)."
        )

    for plan_idx, (current_model, model_max_retries, is_wrap_back) in enumerate(attempt_plan):
        if cancel_event and hasattr(cancel_event, "is_set") and cancel_event.is_set():
            raise InterruptedError("عملیات توسط کاربر لغو شد.")

        if is_wrap_back:
            msg_try = f"[{stage_name}] Tail exhausted; wrap-back single attempt on '{current_model}'..."
        else:
            msg_try = f"[{stage_name}] Calling '{current_model}'..."
        if logger:
            logger.log(msg_try)
        else:
            print(f"  {msg_try}")

        for attempt in range(model_max_retries):
            if cancel_event and hasattr(cancel_event, "is_set") and cancel_event.is_set():
                raise InterruptedError("عملیات توسط کاربر لغو شد.")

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
                is_daily_quota = (
                    "daily" in err_str or
                    "per day" in err_str or
                    "quota metric 'requests'" in err_str or
                    "quota metric 'generatecontent requests per day'" in err_str or
                    ("429" in err_str and "resource_exhausted" in err_str and "minute" not in err_str)
                )

                next_model = None
                for cand_m, _, _ in attempt_plan[plan_idx + 1:]:
                    if not is_model_exhausted(cand_m):
                        next_model = cand_m
                        break

                if is_daily_quota:
                    mark_model_exhausted(current_model)
                    quota_warn = f"[{stage_name}] Model '{current_model}' exhausted daily quota (RPD). Fast-failing over without retry..."
                    if logger:
                        logger.log(quota_warn, level="WARN")
                    else:
                        print(f"  {quota_warn}")

                    if progress_callback:
                        progress_callback({
                            "stage": "model_fallback",
                            "failed_model": current_model,
                            "next_model": next_model or "پشتیبان",
                            "reason": "daily_quota",
                            "message": f"اتمام سهمیه روزانه مدل {current_model}. انتقال خودکار به مدل {next_model or 'پشتیبان'}..."
                        })
                    break

                is_timeout_or_504 = (
                    "504" in err_str or
                    "deadline_exceeded" in err_str or
                    "deadline expired" in err_str or
                    "timeout" in err_str
                )

                is_transient = (
                    not is_timeout_or_504 and (
                        "503" in err_str or
                        "unavailable" in err_str or
                        "high demand" in err_str or
                        "429" in err_str or
                        "quota" in err_str or
                        "disconnected" in err_str
                    )
                )
                if is_transient and attempt < model_max_retries - 1:
                    wait_s = (2 ** attempt) * 2
                    retry_msg = f"[{stage_name}] '{current_model}' busy ({str(e)[:60]}). Waiting {wait_s}s (attempt {attempt + 1}/{model_max_retries})..."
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
                    if progress_callback and next_model:
                        progress_callback({
                            "stage": "model_fallback",
                            "failed_model": current_model,
                            "next_model": next_model,
                            "reason": "error",
                            "message": f"خطا در مدل {current_model} ({str(e)[:50]}). انتقال به مدل {next_model}..."
                        })
                    break

    raise RuntimeError(f"[{stage_name}] All candidate models in pool failed or returned empty text.")


def execute_stage1_chunk(
    chunk_path: Path,
    course_key: str,
    memory_data: dict,
    model_name: str = DEFAULT_MODEL,
    dry_run: bool = False,
    logger: Optional[SessionLogger] = None,
    candidate_pool: Optional[list[str]] = None,
    start_index: int = 0
) -> tuple[str, str]:
    if dry_run:
        return "[00:00:00] [Dry Run Stage 1 Transcription] متن شبیه‌سازی‌شده پیاده‌سازی صوت.", "dry-run"

    client = get_genai_client()
    prompt = render_stage1_prompt(course_key, memory_data)

    uploaded_file = upload_and_wait_active(client, chunk_path, logger=logger)
    try:
        active_model = resolve_model_name(model_name)
        pool = candidate_pool if candidate_pool is not None else STAGE1_FALLBACK_POOL
        raw_transcript, used_model = call_gemini_with_fallback(
            client=client,
            contents=[uploaded_file, prompt],
            primary_model=active_model,
            candidate_pool=pool,
            stage_name="Stage 1 Audio",
            logger=logger,
            start_index=start_index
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
    logger: Optional[SessionLogger] = None,
    candidate_pool: Optional[list[str]] = None,
    start_index: int = 0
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
    prompt = get_stage2_system_prompt(course_key=course_key) + f"\n\n### Raw Transcript:\n{raw_transcript}"

    active_model = resolve_model_name(model_name)
    if "transcribe" in active_model:
        active_model = DEFAULT_MODEL

    pool = candidate_pool if candidate_pool is not None else STAGE2_FALLBACK_POOL
    response_text, used_model = call_gemini_with_fallback(
        client=client,
        contents=[prompt],
        primary_model=active_model,
        candidate_pool=pool,
        stage_name="Stage 2 Polish",
        logger=logger,
        start_index=start_index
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

BATCH_MANIFEST_FILE = config_loader.BATCH_MANIFEST_PATH
BATCH_REGISTRY_FILE = config_loader.BATCH_REGISTRY_PATH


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
            data = json.load(f)
        # Migrate / enrich older entries missing metadata
        changed = False
        for f_hash, entry in data.items():
            if not entry.get("stem") and entry.get("local_path"):
                lp = Path(entry["local_path"])
                if lp.parent.name == ".scratch":
                    entry["stem"] = lp.parent.parent.name
                    entry["chunk_name"] = lp.name
                    try:
                        entry["chunk_index"] = int(lp.stem.replace("chunk_", ""))
                    except Exception:
                        entry["chunk_index"] = 0
                    entry["custom_id"] = f"{entry['stem']}__chk{entry['chunk_index']:03d}"
                    changed = True
        if changed:
            atomic_save_json(data, BATCH_MANIFEST_FILE)
        return data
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


def make_cloud_display_name(stem: str, chunk_index: int, file_hash: str) -> str:
    safe_stem = re.sub(r"[^\w\-.]", "_", stem).strip("_")[:40]
    return f"unitranscript__{safe_stem}__chk{chunk_index:03d}__{file_hash[:10]}"


def upload_with_ttl_manifest(
    client: Any,
    file_path: Path,
    stem: str = "",
    chunk_index: int = 0,
    custom_id: str = "",
    source_audio: str = "",
    max_retries: int = 3,
    logger: Optional[SessionLogger] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
) -> Any:
    """
    Uploads audio chunk with 48h TTL caching and rich segment identification.
    Reuses existing Google Files API asset if:
    1. Chunk file hash exists in local manifest with TTL > 4h.
    2. OR an active file exists on Google Cloud matching this segment's display_name.
    Immediately persists manifest to survive unexpected process termination or network drops.
    """
    manifest = load_batch_manifest()
    file_hash = compute_file_sha256(file_path)
    now_ts = time.time()

    if not stem and file_path.parent.name == ".scratch":
        stem = file_path.parent.parent.name
    if not source_audio:
        source_audio = f"{stem}.m4a" if stem else file_path.name
    if not custom_id:
        custom_id = f"{stem}__chk{chunk_index:03d}" if stem else file_path.stem

    display_name = make_cloud_display_name(stem or "chunk", chunk_index, file_hash)

    # 1. Check local manifest by hash
    if file_hash in manifest:
        cached = manifest[file_hash]
        expires_at = cached.get("expires_at", 0)
        file_name = cached.get("google_file_name")
        # Proactively re-upload if less than 4 hours remaining (14,400s)
        if (expires_at - now_ts) > 14400 and file_name:
            try:
                existing = client.files.get(name=file_name)
                state_str = str(getattr(existing, "state", "ACTIVE"))
                if not state_str.endswith("FAILED"):
                    rem_h = round((expires_at - now_ts) / 3600, 1)
                    label = f"{stem} (قطعه {chunk_index + 1})" if stem else file_path.name
                    msg = f"Reusing cached Google Files API asset for {label} -> {file_name} (TTL remaining: {rem_h}h)"
                    if logger:
                        logger.log(msg)
                    else:
                        print(f"  {msg}")
                    if progress_callback:
                        progress_callback({
                            "stage": "upload_cached",
                            "file_name": file_path.name,
                            "stem": stem,
                            "chunk_index": chunk_index,
                            "custom_id": custom_id,
                            "google_file_name": file_name,
                            "display_name": display_name,
                            "ttl_remaining_hours": rem_h,
                            "message": f"استفاده از فایل کَش‌شده {label} در گوگل ({rem_h} ساعت اعتبار باقی‌مانده)"
                        })
                    cached["stem"] = stem
                    cached["chunk_index"] = chunk_index
                    cached["chunk_name"] = file_path.name
                    cached["custom_id"] = custom_id
                    cached["source_audio"] = source_audio
                    cached["display_name"] = display_name
                    save_batch_manifest(manifest)
                    return existing
            except Exception:
                pass

    # 2. Resumption check: If app was terminated or connection dropped,
    # check if Google Cloud already has this segment by querying active cloud files
    try:
        expected_prefix = f"unitranscript__{re.sub(r'[^\w\-.]', '_', stem).strip('_')[:40]}__chk{chunk_index:03d}__"
        cloud_pager = client.files.list()
        for cf in cloud_pager:
            cf_dname = cf.display_name or ""
            cf_state = str(getattr(cf, "state", ""))
            if (
                cf_dname.startswith(expected_prefix)
                and not cf_state.endswith("FAILED")
            ):
                verified = client.files.get(name=cf.name)
                rem_h = 44.0
                label = f"{stem} (قطعه {chunk_index + 1})"
                rec_msg = f"Recovered existing Google Cloud asset for {label} via cloud display_name '{cf_dname}' -> {cf.name}"
                if logger:
                    logger.log(rec_msg)
                else:
                    print(f"  {rec_msg}")
                if progress_callback:
                    progress_callback({
                        "stage": "upload_cached",
                        "file_name": file_path.name,
                        "stem": stem,
                        "chunk_index": chunk_index,
                        "custom_id": custom_id,
                        "google_file_name": cf.name,
                        "display_name": cf_dname,
                        "ttl_remaining_hours": rem_h,
                        "message": f"بازیابی و استفاده از قطعه قبلاً آپلودشده {label} در گوگل ({cf.name})"
                    })
                manifest[file_hash] = {
                    "google_file_name": cf.name,
                    "google_file_uri": getattr(cf, "uri", ""),
                    "local_path": str(file_path),
                    "stem": stem,
                    "chunk_index": chunk_index,
                    "chunk_name": file_path.name,
                    "custom_id": custom_id,
                    "source_audio": source_audio,
                    "display_name": cf_dname,
                    "uploaded_at": now_ts,
                    "expires_at": now_ts + (48 * 3600)
                }
                save_batch_manifest(manifest)
                return verified
    except Exception:
        pass

    # 3. Not found in cache or cloud -> Upload with display_name
    uploaded = upload_and_wait_active(
        client,
        file_path,
        display_name=display_name,
        max_retries=max_retries,
        logger=logger,
        progress_callback=progress_callback
    )

    manifest[file_hash] = {
        "google_file_name": uploaded.name,
        "google_file_uri": getattr(uploaded, "uri", ""),
        "local_path": str(file_path),
        "stem": stem,
        "chunk_index": chunk_index,
        "chunk_name": file_path.name,
        "custom_id": custom_id,
        "source_audio": source_audio,
        "display_name": display_name,
        "uploaded_at": now_ts,
        "expires_at": now_ts + (48 * 3600)  # 48h TTL
    }
    save_batch_manifest(manifest)
    return uploaded


def _extract_short_error(err_text: str) -> str:
    if "RESOURCE_EXHAUSTED" in err_text or "429" in err_text:
        return "اتمام سهمیه (Rate Limit)"
    if "FAILED_PRECONDITION" in err_text:
        return "نیاز به پرداخت Pay-as-you-go"
    if "NOT_FOUND" in err_text or "404" in err_text:
        return "عدم دسترسی به مدل در Batch API"
    if "PERMISSION_DENIED" in err_text or "403" in err_text:
        return "عدم دسترسی به این مدل"
    clean = err_text.splitlines()[0] if err_text else "خطای سرویس"
    return clean[:45]


def get_default_model() -> str:
    """Returns the active default Gemini model from models_config.json (safe fallback)."""
    try:
        cfg = config_loader.load_models_config()
        dm = str(cfg.get("default_model", "") or "").strip()
        if dm:
            return dm
    except Exception:
        pass
    return DEFAULT_MODEL


def get_model_rpm(model_id: str) -> int:
    resolved = resolve_model_name(model_id)
    for m in get_supported_models() + SUPPORTED_MODELS:
        if m["id"] == resolved or resolve_model_name(m["id"]) == resolved:
            return m.get("rpm", 5)
    return 5


def submit_direct_pipeline(
    audio_files: list[Path],
    course_key: str = "auto",
    model_name: str = DEFAULT_MODEL,
    candidate_models: Optional[list[str]] = None,
    auto_fallback: bool = True,
    segment_time_sec: int = 900,
    output_root: str = "output",
    generate_srt: bool = True,
    keep_scratch: bool = False,
    dry_run: bool = False,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    logger: Optional[SessionLogger] = None,
    cancel_event: Optional[Any] = None,
    resume: bool = True,
    polish: bool = False
) -> dict:
    """
    Executes serial, chunk-by-chunk transcription using modern google.genai
    client.models.generate_content API (Option #1).
    Minimizes token consumption by enforcing strictly serial chunk execution,
    reusing local chunk transcripts (.scratch) and Google Cloud Files API assets,
    with adaptive RPM rate-limit pacing and sticky model demotion.
    """
    if not dry_run:
        verify_outbound_ip()
        client = get_genai_client()
    else:
        client = None

    active_model = resolve_model_name(model_name)
    base_output_dir = Path(output_root).resolve()
    memory_data = load_lexicon_memory()

    models_pool = []
    if candidate_models and auto_fallback:
        for m in candidate_models:
            res_m = resolve_model_name(m)
            if res_m not in models_pool:
                models_pool.append(res_m)

    if active_model in models_pool:
        models_pool.remove(active_model)
    models_pool.insert(0, active_model)

    if auto_fallback:
        dynamic_models = get_supported_models()
        default_chain = [m["id"] for m in sorted(dynamic_models, key=lambda x: x.get("rank", 99))]
        for m in default_chain:
            res_m = resolve_model_name(m)
            if res_m not in models_pool:
                models_pool.append(res_m)
    else:
        models_pool = [active_model]

    if progress_callback:
        progress_callback({
            "stage": "start",
            "total_files": len(audio_files),
            "model": active_model,
            "message": f"آغاز آماده‌سازی و پیاده‌سازی هوشمند {len(audio_files)} جلسه با مدل {active_model}..."
        })

    all_chunk_specs = []
    stems = []
    print(f"\n[Direct Engine] Preparing chunks for {len(audio_files)} lecture(s)...")

    for file_idx, audio_path in enumerate(audio_files):
        if cancel_event and hasattr(cancel_event, "is_set") and cancel_event.is_set():
            raise InterruptedError("عملیات توسط کاربر لغو شد.")

        audio_path = Path(audio_path).resolve()
        stem = audio_path.stem
        if stem not in stems:
            stems.append(stem)
        course_resolved = resolve_course_key(course_key, filename=audio_path.name)
        lecture_dir, scratch_dir = prepare_output_directory(stem, base_output_dir, resume=resume)

        if progress_callback:
            progress_callback({
                "stage": "conditioning",
                "file_index": file_idx + 1,
                "total_files": len(audio_files),
                "file_name": audio_path.name,
                "message": f"بررسی کَش و آماده‌سازی قطعات صوتی {audio_path.name}..."
            })

        chunks_with_durations = run_stage0_audio_conditioning(
            audio_path, scratch_dir, segment_time_sec, logger=logger
        )

        prompt = render_stage1_prompt(course_resolved, memory_data)

        cumulative_offset = 0.0
        for idx, (chunk_file, duration) in enumerate(chunks_with_durations):
            custom_id = f"{stem}__chk{idx:03d}"
            all_chunk_specs.append({
                "chunk_file": chunk_file,
                "duration": duration,
                "custom_id": custom_id,
                "stem": stem,
                "chunk_index": idx,
                "offset": cumulative_offset,
                "course": course_resolved,
                "prompt": prompt,
                "scratch_dir": scratch_dir,
                "lecture_dir": lecture_dir,
                "source_audio": audio_path.name,
                "source_audio_path": audio_path
            })
            cumulative_offset += duration

        if progress_callback:
            progress_callback({
                "stage": "conditioned",
                "file_index": file_idx + 1,
                "file_name": audio_path.name,
                "chunks_count": len(chunks_with_durations),
                "message": f"فایل {audio_path.name} به {len(chunks_with_durations)} قطعه تقسیم شد."
            })

    total_chunks = len(all_chunk_specs)
    if progress_callback:
        progress_callback({
            "stage": "all_chunks_ready",
            "total_chunks": total_chunks,
            "chunks": [
                {
                    "custom_id": c["custom_id"],
                    "stem": c["stem"],
                    "chunk_index": c["chunk_index"],
                    "duration": c["duration"],
                    "status": "pending"
                }
                for c in all_chunk_specs
            ],
            "message": f"مجموعاً {total_chunks} قطعه آماده پیاده‌سازی پیوسته است."
        })

    completed_by_stem = {s: [] for s in stems}
    last_request_time = 0.0
    succeeded_count = 0
    failed_count = 0
    deliverable_paths = []
    assembled_stems = set()

    def _check_and_assemble_stem(target_stem: str, winning_model_override: Optional[str] = None):
        if target_stem in assembled_stems:
            return
        expected_chunks = sum(1 for c in all_chunk_specs if c["stem"] == target_stem)
        done_chunks = completed_by_stem[target_stem]
        if len(done_chunks) == expected_chunks:
            assembled_stems.add(target_stem)
            done_chunks.sort(key=lambda x: x["chunk_index"])
            raw_pieces = [c["text"] for c in done_chunks]
            joined_text = "\n\n".join(raw_pieces)

            # Sample spec item for metadata
            first_item = next(c for c in all_chunk_specs if c["stem"] == target_stem)
            course_key_val = first_item["course"]
            frontmatter = build_obsidian_frontmatter(
                title=target_stem,
                course_key=course_key_val,
                date_str=datetime.date.today().isoformat(),
                duration_sec=sum(c["duration"] for c in done_chunks)
            )
            full_raw_doc = f"{frontmatter}{joined_text}\n"

            lecture_dir = first_item["lecture_dir"]
            raw_out_path = lecture_dir / f"{target_stem}_raw.txt"
            raw_out_path.write_text(full_raw_doc, encoding="utf-8")

            srt_out_path = lecture_dir / f"{target_stem}.srt"
            if generate_srt:
                chunk_tuples = [(c["text"], c["offset"], c["duration"]) for c in done_chunks]
                srt_content = build_srt_from_transcripts(chunk_tuples)
                srt_out_path.write_text(srt_content, encoding="utf-8")

            used_m = winning_model_override or active_model
            log_out_path = lecture_dir / f"{target_stem}_transcription.log"
            log_out_path.write_text(
                f"Transcription completed on {datetime.datetime.now().isoformat()}\n"
                f"Model: {used_m}\nTotal Chunks: {len(done_chunks)}\n"
                f"Total Words: {len(joined_text.split())}\n",
                encoding="utf-8"
            )

            if polish and not dry_run:
                try:
                    polished_md, audits, _s2_model = run_stage2_polish_and_audit(
                        raw_transcript=joined_text,
                        course_key=course_key_val,
                        model_name=used_m,
                        logger=logger,
                    )
                    if polished_md:
                        notes_out_path = lecture_dir / f"{target_stem}_notes.md"
                        notes_out_path.write_text(f"{frontmatter}{polished_md}\n", encoding="utf-8")
                    if audits:
                        update_lexicon_with_audits(
                            memory_path=None,
                            course_key=course_key_val,
                            audit_items=audits,
                            lecture_id=target_stem,
                            logger=logger,
                        )
                except Exception as p_err:
                    if logger:
                        logger.log(f"Stage 2 polish skipped for {target_stem}: {p_err}", level="WARNING")

            deliverable_paths.append({
                "stem": target_stem,
                "raw_txt": str(raw_out_path),
                "srt": str(srt_out_path),
                "log": str(log_out_path)
            })

            if progress_callback:
                progress_callback({
                    "stage": "file_completed",
                    "stem": target_stem,
                    "deliverables": {
                        "raw_txt": str(raw_out_path),
                        "srt": str(srt_out_path),
                        "log": str(log_out_path)
                    },
                    "message": f"پیاده‌سازی جلسه '{target_stem}' با موفقیت به پایان رسید و خروجی‌ها ذخیره شدند."
                })

    print(f"[Direct Engine] Beginning serial execution for {total_chunks} chunk(s) using model '{active_model}'...")

    base_pool = build_ordered_model_pool(active_model, models_pool)
    primary_base_model = base_pool[0]
    current_stem: Optional[str] = None
    file_cursor = 0
    chunk_outcomes: Dict[str, Dict[str, Any]] = {}

    for chunk_idx, item in enumerate(all_chunk_specs):
        if cancel_event and hasattr(cancel_event, "is_set") and cancel_event.is_set():
            raise InterruptedError("عملیات توسط کاربر لغو شد.")

        stem = item["stem"]
        idx = item["chunk_index"]
        custom_id = item["custom_id"]
        scratch_dir = item["scratch_dir"]
        chunk_file = item["chunk_file"]
        chunk_raw_path = scratch_dir / f"chunk_{idx:03d}_raw.txt"

        # Reset sticky cursor to primary model whenever advancing to a new file in the queue
        if stem != current_stem:
            current_stem = stem
            file_cursor = 0
            active_model = next(
                (m for m in base_pool if not is_model_exhausted(m)),
                primary_base_model
            )

        # 1. Check atomic disk cache (Zero tokens, Zero wait)
        if resume and chunk_raw_path.exists() and chunk_raw_path.stat().st_size > 15:
            try:
                cached_text = chunk_raw_path.read_text(encoding="utf-8", errors="replace")
                if len(cached_text.strip()) >= 15:
                    words = len(cached_text.split())
                    completed_by_stem[stem].append({
                        "chunk_index": idx,
                        "text": cached_text,
                        "duration": item["duration"],
                        "offset": item["offset"]
                    })
                    succeeded_count += 1
                    chunk_outcomes[custom_id] = {"status": "SUCCEEDED", "model": "cached"}
                    rec_msg = f"Reusing cached transcription for {stem} (قطعه {idx + 1}): {words} words."
                    if logger:
                        logger.log(rec_msg)
                    else:
                        print(f"  {rec_msg}")
                    snippet = cached_text[:120].strip().replace("\n", " ") + "..." if len(cached_text) > 120 else cached_text.strip()
                    if progress_callback:
                        progress_callback({
                            "stage": "chunk_transcribed",
                            "custom_id": custom_id,
                            "stem": stem,
                            "chunk_index": idx,
                            "total_chunks": total_chunks,
                            "model": "cached",
                            "words_count": words,
                            "snippet": snippet,
                            "message": f"استفاده از متن کَش‌شده قطعه {idx + 1} از {total_chunks} ({words} کلمه)"
                        })
                    # Process lecture assembly if this was the last chunk of the stem
                    _check_and_assemble_stem(stem)
                    continue
            except Exception:
                pass

        # 2. Mid-run Geo-Guard verification (guarded with pause loop)
        if not dry_run:
            vpn_retries = 0
            while vpn_retries < 36:  # 36 * 5s = 180s (3 minutes)
                if cancel_event and hasattr(cancel_event, "is_set") and cancel_event.is_set():
                    raise InterruptedError("عملیات توسط کاربر لغو شد.")
                try:
                    verify_outbound_ip()
                    break
                except (IranianIPBlockedException, GeoCheckFailedException) as geo_err:
                    vpn_retries += 1
                    vpn_msg = f"⚠️ عدم دسترسی به اینترنت آزاد (احتمال قطع VPN). تلاش مجدد تا ۵ ثانیه ({vpn_retries}/36)..."
                    if logger:
                        logger.log(vpn_msg, level="WARN")
                    else:
                        print(f"  {vpn_msg}")
                    if progress_callback:
                        progress_callback({
                            "stage": "waiting_for_vpn",
                            "error": str(geo_err),
                            "message": vpn_msg
                        })
                    time.sleep(5.0)
            else:
                raise ConnectionError("ارتباط امن اینترنت در حین پیاده‌سازی قطع شد و پس از ۳ دقیقه بازیابی نگردید.")

        # Determine effective model from current sticky cursor before telemetry & RPM pacing
        effective_model = next(
            (m for m in base_pool[file_cursor:] if not is_model_exhausted(m)),
            None
        ) or next(
            (m for m in base_pool[:file_cursor] if not is_model_exhausted(m)),
            active_model
        )
        active_model = effective_model

        # 3. Notify chunk start
        if progress_callback:
            progress_callback({
                "stage": "chunk_transcribing",
                "custom_id": custom_id,
                "stem": stem,
                "chunk_index": idx,
                "total_chunks": total_chunks,
                "model": active_model,
                "message": f"در حال پیاده‌سازی گفتار قطعه {idx + 1} از {total_chunks} با مدل {active_model}..."
            })

        extracted_text = ""
        used_model = active_model
        chunk_failed = False

        if dry_run:
            extracted_text = f"[00:00:00] این یک متن شبیه‌سازی شده برای جلسه {stem} قطعه {idx + 1} است (تست حالت Direct)."
            used_model = active_model
            time.sleep(0.02)
        else:
            # 4. Upload or reuse cloud asset (48h TTL)
            uploaded = upload_with_ttl_manifest(
                client=client,
                file_path=chunk_file,
                stem=stem,
                chunk_index=idx,
                custom_id=custom_id,
                source_audio=item["source_audio"],
                logger=logger,
                progress_callback=progress_callback
            )

            # 5. Adaptive RPM pacing sleep (respects 5 RPM vs 15 RPM models)
            active_rpm = get_model_rpm(active_model)
            min_interval = 13.0 if active_rpm <= 5 else 4.5
            now_ts = time.time()
            elapsed = now_ts - last_request_time
            if last_request_time > 0 and elapsed < min_interval:
                wait_sec = min_interval - elapsed
                time.sleep(wait_sec)

            # 6. Model invocation with per-file sticky cursor & single-attempt wrap-back
            try:
                extracted_text, used_model = call_gemini_with_fallback(
                    client=client,
                    contents=[item["prompt"], uploaded],
                    primary_model=primary_base_model,
                    candidate_pool=base_pool,
                    stage_name=f"Stage 1 [{stem} chk{idx:03d}]",
                    logger=logger,
                    progress_callback=progress_callback,
                    cancel_event=cancel_event,
                    start_index=file_cursor
                )
                last_request_time = time.time()
                if used_model in base_pool:
                    file_cursor = base_pool.index(used_model)
                    active_model = used_model
            except Exception as chunk_err:
                chunk_failed = True
                err_msg = f"خطا در پیاده‌سازی قطعه {idx + 1}: {chunk_err}"
                if logger:
                    logger.log(err_msg, level="ERROR")
                else:
                    print(f"  {err_msg}")
                failed_count += 1
                chunk_outcomes[custom_id] = {"status": "FAILED", "error": str(chunk_err)}
                if progress_callback:
                    progress_callback({
                        "stage": "chunk_failed",
                        "custom_id": custom_id,
                        "stem": stem,
                        "chunk_index": idx,
                        "total_chunks": total_chunks,
                        "error": str(chunk_err),
                        "message": err_msg
                    })

        if chunk_failed:
            continue

        # 7. Atomically save chunk text to .scratch (only on verified success)
        try:
            chunk_raw_path.write_text(extracted_text, encoding="utf-8")
        except Exception:
            pass

        words = len(extracted_text.split())
        completed_by_stem[stem].append({
            "chunk_index": idx,
            "text": extracted_text,
            "duration": item["duration"],
            "offset": item["offset"]
        })
        succeeded_count += 1
        chunk_outcomes[custom_id] = {"status": "SUCCEEDED", "model": used_model}

        snippet = extracted_text[:120].strip().replace("\n", " ") + "..." if len(extracted_text) > 120 else extracted_text.strip()
        if progress_callback:
            progress_callback({
                "stage": "chunk_transcribed",
                "custom_id": custom_id,
                "stem": stem,
                "chunk_index": idx,
                "total_chunks": total_chunks,
                "model": used_model,
                "words_count": words,
                "snippet": snippet,
                "message": f"پیاده‌سازی قطعه {idx + 1} از {total_chunks} با مدل {used_model} تکمیل شد ({words} کلمه)."
            })

        # 8. Check and assemble stem if all chunks for this lecture are done
        _check_and_assemble_stem(stem, winning_model_override=used_model)

    job_state = "JOB_STATE_FAILED" if (succeeded_count == 0 and failed_count > 0) else "JOB_STATE_SUCCEEDED"
    job_id = f"direct_{int(time.time())}_{secrets.token_hex(4)}"
    registry = load_batch_registry()
    registry_items = []
    for c in all_chunk_specs:
        outcome = chunk_outcomes.get(c["custom_id"], {"status": "FAILED"})
        item_rec = {
            "custom_id": c["custom_id"],
            "stem": c["stem"],
            "chunk_index": c["chunk_index"],
            "status": outcome.get("status", "FAILED"),
        }
        if outcome.get("error"):
            item_rec["error"] = outcome["error"]
        registry_items.append(item_rec)

    registry["batch_jobs"][job_id] = {
        "job_id": job_id,
        "model": active_model,
        "created_at": datetime.datetime.now().isoformat(),
        "state": job_state,
        "pipeline": "option1_direct_sequential",
        "stems": stems,
        "items": registry_items,
        "summary": {
            "total_items": total_chunks,
            "succeeded_items": succeeded_count,
            "failed_items": failed_count
        },
        "deliverables": deliverable_paths
    }
    save_batch_registry(registry)

    if progress_callback:
        progress_callback({
            "stage": "completed",
            "job_id": job_id,
            "model": active_model,
            "total_chunks": total_chunks,
            "succeeded_chunks": succeeded_count,
            "failed_chunks": failed_count,
            "message": f"پیاده‌سازی تمامی {len(audio_files)} جلسه با مدل {active_model} با موفقیت به پایان رسید."
        })

    return {
        "status": "completed",
        "job_id": job_id,
        "model": active_model,
        "stems": stems,
        "total_chunks": total_chunks,
        "chunks_count": total_chunks,
        "succeeded_chunks": succeeded_count,
        "failed_chunks": failed_count,
        "deliverables": deliverable_paths
    }


def submit_batch_pipeline(
    audio_files: list[Path],
    course_key: str = "auto",
    model_name: str = DEFAULT_MODEL,
    segment_time_sec: int = 900,
    output_root: str = "output",
    detach: bool = False,
    dry_run: bool = False,
    logger: Optional[SessionLogger] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    auto_fallback: bool = True,
    candidate_models: Optional[list[str]] = None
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
    memory_data = load_lexicon_memory()

    if progress_callback:
        progress_callback({
            "stage": "start",
            "total_files": len(audio_files),
            "model": active_model,
            "message": f"آغاز آماده‌سازی {len(audio_files)} جلسه برای مدل {active_model}..."
        })

    all_chunk_specs = []
    print(f"\n[Batch Engine] Preparing chunks for {len(audio_files)} lecture(s)...")

    for file_idx, audio_path in enumerate(audio_files):
        audio_path = Path(audio_path).resolve()
        stem = audio_path.stem
        course_resolved = resolve_course_key(course_key, filename=audio_path.name)
        lecture_dir, scratch_dir = prepare_output_directory(stem, base_output_dir, resume=True)

        if progress_callback:
            progress_callback({
                "stage": "conditioning",
                "file_index": file_idx + 1,
                "total_files": len(audio_files),
                "file_name": audio_path.name,
                "message": f"بررسی کَش و آماده‌سازی قطعات صوتی {audio_path.name}..."
            })

        chunks_with_durations = run_stage0_audio_conditioning(
            audio_path, scratch_dir, segment_time_sec, logger=logger
        )

        prompt = render_stage1_prompt(course_resolved, memory_data)

        cumulative_offset = 0.0
        for idx, (chunk_file, duration) in enumerate(chunks_with_durations):
            custom_id = f"{stem}__chk{idx:03d}"
            all_chunk_specs.append({
                "chunk_file": chunk_file,
                "duration": duration,
                "custom_id": custom_id,
                "stem": stem,
                "chunk_index": idx,
                "offset": cumulative_offset,
                "course": course_resolved,
                "prompt": prompt
            })
            cumulative_offset += duration

        if progress_callback:
            progress_callback({
                "stage": "conditioned",
                "file_index": file_idx + 1,
                "file_name": audio_path.name,
                "chunks_count": len(chunks_with_durations),
                "message": f"فایل {audio_path.name} به {len(chunks_with_durations)} قطعه برش داده شد."
            })

    total_chunks = len(all_chunk_specs)
    if progress_callback:
        progress_callback({
            "stage": "all_chunks_ready",
            "total_chunks": total_chunks,
            "chunks": [
                {
                    "custom_id": c["custom_id"],
                    "stem": c["stem"],
                    "chunk_index": c["chunk_index"],
                    "duration": c["duration"],
                    "status": "pending"
                }
                for c in all_chunk_specs
            ],
            "message": f"مجموعاً {total_chunks} قطعه آماده بررسی کَش و آپلود به گوگل است."
        })

    batch_requests = []
    job_item_manifest = []

    for chunk_idx, item in enumerate(all_chunk_specs):
        chunk_file = item["chunk_file"]
        custom_id = item["custom_id"]

        if progress_callback:
            progress_callback({
                "stage": "upload_checking",
                "chunk_index": chunk_idx,
                "total_chunks": total_chunks,
                "custom_id": custom_id,
                "file_name": chunk_file.name,
                "message": f"بررسی کَش و آپلود قطعه {chunk_idx + 1} از {total_chunks} ({chunk_file.name})..."
            })

        if not dry_run:
            uploaded = upload_with_ttl_manifest(
                client=client,
                file_path=chunk_file,
                stem=item["stem"],
                chunk_index=item["chunk_index"],
                custom_id=custom_id,
                source_audio=f"{item['stem']}.m4a",
                logger=logger,
                progress_callback=progress_callback
            )
            req = types.InlinedRequest(
                contents=[item["prompt"], uploaded],
                metadata={
                    "custom_id": custom_id,
                    "stem": item["stem"],
                    "chunk_index": str(item["chunk_index"]),
                    "offset": str(item["offset"]),
                    "duration": str(item["duration"]),
                    "course": item["course"]
                }
            )
            batch_requests.append(req)

        job_item_manifest.append({
            "custom_id": custom_id,
            "stem": item["stem"],
            "chunk_index": item["chunk_index"],
            "offset": item["offset"],
            "duration": item["duration"],
            "course": item["course"]
        })

    now_iso = datetime.datetime.now().isoformat()

    # Build fallback models sequence
    models_to_try = []
    if candidate_models and auto_fallback:
        for m in candidate_models:
            resolved = resolve_model_name(m)
            if resolved not in models_to_try:
                models_to_try.append(resolved)

    if active_model in models_to_try:
        models_to_try.remove(active_model)
    models_to_try.insert(0, active_model)

    if auto_fallback:
        default_chain = [
            m["id"] for m in sorted(SUPPORTED_BATCH_MODELS, key=lambda x: x.get("rank", 99))
        ]
        for m in default_chain:
            resolved = resolve_model_name(m)
            if resolved not in models_to_try:
                models_to_try.append(resolved)
    else:
        models_to_try = [active_model]

    if dry_run:
        job_id = f"mock_batch_{int(time.time())}"
        initial_state = "JOB_STATE_PENDING"
    else:
        batch_job = None
        last_error = None
        attempted_models = []

        for m_idx, current_model in enumerate(models_to_try):
            attempted_models.append(current_model)
            if progress_callback:
                progress_callback({
                    "stage": "submitting_batch",
                    "model": current_model,
                    "model_index": m_idx + 1,
                    "total_models": len(models_to_try),
                    "chunk_count": len(batch_requests),
                    "message": f"در حال ارسال {len(batch_requests)} بخش به پردازش ابری Gemini Cloud با مدل {current_model}..."
                })

            print(f"[Batch Engine] Submitting {len(batch_requests)} chunk(s) to Gemini Cloud Batch ({current_model})...")
            try:
                batch_job = client.batches.create(
                    model=current_model,
                    src=batch_requests
                )
                active_model = current_model
                job_id = str(batch_job.name)
                initial_state = str(getattr(batch_job, "state", "JOB_STATE_PENDING"))
                print(f"[Batch Engine] Successfully created batch job '{job_id}' using model '{active_model}'.")
                break
            except Exception as e:
                last_error = e
                err_text = str(e)
                short_reason = _extract_short_error(err_text)
                print(f"[Batch Engine] Warning: Batch creation failed on '{current_model}': {err_text[:120]}")

                has_next = auto_fallback and (m_idx < len(models_to_try) - 1)
                if has_next:
                    next_model = models_to_try[m_idx + 1]
                    fallback_msg = (
                        f"مدل {current_model} با خطا ({short_reason}) مواجه شد. "
                        f"انتقال خودکار به مدل جایگزین: {next_model}..."
                    )
                    if logger:
                        logger.log(fallback_msg, level="WARN")
                    if progress_callback:
                        progress_callback({
                            "stage": "model_fallback",
                            "failed_model": current_model,
                            "next_model": next_model,
                            "error": err_text,
                            "short_reason": short_reason,
                            "message": fallback_msg
                        })
                    time.sleep(1.0)
                else:
                    break

        if batch_job is None:
            err_text = str(last_error) if last_error else "خطای ناشناخته در ارتباط با سرور ابری"
            diag_hint = ""
            if "FAILED_PRECONDITION" in err_text or "400" in err_text:
                diag_hint = (
                    "خطای پیش‌شرط سرویس گوگل (FAILED_PRECONDITION): "
                    "سرویس Batch API در گوگل نیازمند اتصال کارت اعتباری یا پلن پرداخت (Billing / Pay-as-you-go) "
                    "در حساب Google AI Studio یا استفاده از کلید دارای سهمیه ابری است."
                )
            elif "404" in err_text or "NOT_FOUND" in err_text:
                diag_hint = f"مدل‌های انتخابی ({', '.join(attempted_models)}) در سرویس Batch API این منطقه یا حساب در دسترس نیستند."
            elif "RESOURCE_EXHAUSTED" in err_text or "429" in err_text:
                diag_hint = f"سهمیه مجاز (Quota / Rate Limit) تمام مدل‌های آزموده‌شده به پایان رسیده است."

            fail_msg = f"{diag_hint}\n{err_text}" if diag_hint else f"خطا در ایجاد پردازش ابری برای تمامی مدل‌ها ({', '.join(attempted_models)}): {err_text}"
            if progress_callback:
                progress_callback({
                    "stage": "failed",
                    "error": fail_msg,
                    "error_code": 400 if "FAILED_PRECONDITION" in err_text else 500,
                    "raw_error": err_text,
                    "message": fail_msg
                })
            raise RuntimeError(fail_msg) from last_error

    registry = load_batch_registry()
    registry["batch_jobs"][job_id] = {
        "job_id": job_id,
        "model": active_model,
        "created_at": now_iso,
        "state": initial_state,
        "items": job_item_manifest,
        "stems": list({item["stem"] for item in job_item_manifest}),
        "summary": {
            "total_items": len(job_item_manifest),
            "succeeded_items": 0,
            "failed_items": 0
        }
    }
    save_batch_registry(registry)

    if progress_callback:
        progress_callback({
            "stage": "batch_created",
            "job_id": job_id,
            "model": active_model,
            "state": initial_state,
            "total_chunks": len(job_item_manifest),
            "message": f"وظیفه دسته‌ای {job_id} با مدل {active_model} با موفقیت در گوگل ثبت شد."
        })

    print(f"\n{'='*70}")
    print(f"[Batch Created] Job ID: {job_id}")
    print(f"Model: {active_model} | State: {initial_state} | Total Chunks: {len(job_item_manifest)}")
    print(f"Registered in: {BATCH_REGISTRY_FILE}")
    print(f"{'='*70}\n")

    result = {
        "job_id": job_id,
        "model": active_model,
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
                if hasattr(remote_job, "error") and remote_job.error:
                    job_record["error"] = getattr(remote_job.error, "message", str(remote_job.error))
            except Exception as e:
                print(f"  Warning: Failed to query job '{jid}': {e}")
                continue

        job_record["state"] = new_state
        job_record["updated_at"] = datetime.datetime.now().isoformat()
        print(f"  State: {new_state}")

        if "SUCCEEDED" in new_state:
            print(f"  Job '{jid}' succeeded! Assembling lecture deliverables...")
            extracted_by_id = {}
            chunk_errors_by_id = {}

            if dry_run or not dest:
                for item in job_record.get("items", []):
                    cid = item["custom_id"]
                    extracted_by_id[cid] = f"[00:00:00] [Dry-Run Mock Batch Output] متن تست پیاده‌سازی دسته‌ای."
            else:
                inlined_responses = getattr(dest, "inlined_responses", [])
                for ir in inlined_responses:
                    resp = getattr(ir, "response", None)
                    err = getattr(ir, "error", None)
                    meta = getattr(ir, "metadata", {}) or {}
                    cid = meta.get("custom_id")
                    if not cid and hasattr(resp, "custom_id"):
                        cid = resp.custom_id

                    if err:
                        err_msg = getattr(err, "message", str(err))
                        err_code = getattr(err, "code", "")
                        chunk_errors_by_id[cid] = f"Error {err_code}: {err_msg}".strip()
                    elif resp:
                        candidates = getattr(resp, "candidates", None) or []
                        if candidates and hasattr(candidates[0], "finish_reason"):
                            fr = str(candidates[0].finish_reason)
                            if fr not in ("FinishReason.STOP", "STOP", "1", "0", ""):
                                chunk_errors_by_id[cid] = f"Google Safety / Finish Reason: {fr}"
                        txt = extract_text_from_response(resp)
                        if txt:
                            extracted_by_id[cid] = txt
                        elif cid not in chunk_errors_by_id:
                            chunk_errors_by_id[cid] = "پاسخ متنی خالی از هوش مصنوعی دریافت شد."
                    else:
                        if cid:
                            chunk_errors_by_id[cid] = "بدون پاسخ (No response object in inlined response)"

            # Update item statuses
            for item in job_record.get("items", []):
                cid = item["custom_id"]
                if cid in extracted_by_id:
                    item["status"] = "SUCCEEDED"
                    item["error"] = None
                    item["text_snippet"] = extracted_by_id[cid][:120].strip()
                elif cid in chunk_errors_by_id:
                    item["status"] = "FAILED"
                    item["error"] = chunk_errors_by_id[cid]
                else:
                    item["status"] = "FAILED"
                    item["error"] = "متن این بخش از سرور دریافت نشد."

            succeeded_cnt = sum(1 for it in job_record.get("items", []) if it.get("status") == "SUCCEEDED")
            failed_cnt = sum(1 for it in job_record.get("items", []) if it.get("status") == "FAILED")
            job_record["summary"] = {
                "total_items": len(job_record.get("items", [])),
                "succeeded_items": succeeded_cnt,
                "failed_items": failed_cnt
            }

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
                    if it.get("status") == "SUCCEEDED":
                        chunk_text = extracted_by_id.get(cid, "")
                    else:
                        chunk_text = f"[00:00:00] [خطا در بخش: {it.get('error', 'متن ناموجود')}]"

                    offset = float(it.get("offset", 0.0))
                    dur = float(it.get("duration", 0.0))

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

                out_log = lecture_dir / f"{s}_transcription.log"
                model_used = job_record.get("model", "gemini-2.5-flash")
                joined_text = "\n\n".join(raw_chunks_accum)
                out_log.write_text(
                    f"Transcription completed on {datetime.datetime.now().isoformat()}\n"
                    f"Model: {model_used}\nTotal Chunks: {len(items)}\n"
                    f"Total Words: {len(joined_text.split())}\n",
                    encoding="utf-8"
                )

                shutil.rmtree(str(lecture_dir / ".scratch"), ignore_errors=True)
                print(f"  [Deliverable] Saved: {out_raw_txt}")

        synced_jobs[jid] = {"state": new_state, "updated": True, "record": job_record}

    save_batch_registry(registry)
    return {"status": "ok", "jobs": synced_jobs}


def cancel_batch_job(job_id: str, dry_run: bool = False) -> dict:
    """Cancels a running or pending batch job in Google Cloud."""
    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    if job_id not in jobs:
        raise ValueError(f"وظیفه '{job_id}' در سامانه یافت نشد.")

    if not dry_run and not job_id.startswith("mock_") and not job_id.startswith("api_test_"):
        verify_outbound_ip()
        client = get_genai_client()
        try:
            client.batches.cancel(name=job_id)
        except Exception as e:
            print(f"Warning on batch cancel ({job_id}): {e}")

    jobs[job_id]["state"] = "JOB_STATE_CANCELLED"
    jobs[job_id]["updated_at"] = datetime.datetime.now().isoformat()
    save_batch_registry(registry)
    return {"status": "cancelled", "job_id": job_id}


def delete_batch_job_record(job_id: str) -> dict:
    """Removes a finished, failed, or cancelled job record from registry."""
    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    if job_id in jobs:
        del jobs[job_id]
        save_batch_registry(registry)
        return {"status": "deleted", "job_id": job_id}
    return {"status": "not_found", "job_id": job_id}


def retry_failed_batch_items(
    job_id: str,
    model_name: Optional[str] = None,
    output_root: str = "output",
    detach: bool = True,
    dry_run: bool = False,
    voice_dir: Path = Path("Voice")
) -> dict:
    """
    Finds failed chunk requests in a batch job and submits them as a new batch job.
    """
    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    if job_id not in jobs:
        raise ValueError(f"وظیفه '{job_id}' یافت نشد.")

    job_record = jobs[job_id]
    failed_items = [it for it in job_record.get("items", []) if it.get("status") == "FAILED"]
    if not failed_items:
        raise ValueError("هیچ قطعه ناموفقی برای ارسال مجدد در این وظیفه وجود ندارد.")

    chosen_model = model_name or job_record.get("model", DEFAULT_MODEL)
    failed_stems = list({it["stem"] for it in failed_items})

    # Find corresponding audio files
    audio_paths = []
    for stem in failed_stems:
        for ext in [".m4a", ".mp3", ".wav", ".ogg", ".aac"]:
            p = voice_dir / f"{stem}{ext}"
            if p.exists():
                audio_paths.append(p)
                break

    if not audio_paths:
        if dry_run:
            return {
                "status": "batch_created",
                "job_id": f"mock_retry_{int(time.time())}",
                "state": "JOB_STATE_PENDING",
                "retried_chunks": len(failed_items)
            }
        raise ValueError(f"فایل‌های صوتی مرجع برای جلسات {failed_stems} در پوشه Voice یافت نشد.")

    return submit_batch_pipeline(
        audio_files=audio_paths,
        course_key="auto",
        model_name=chosen_model,
        output_root=output_root,
        detach=detach,
        dry_run=dry_run
    )


def delete_cloud_cached_file(identifier: str, client: Any = None) -> dict:
    """
    Deletes a specific cached file from Google Cloud Files API and removes it from .batch_manifest.json.
    `identifier` can be a file_hash, google_file_name (e.g. files/xxx), or custom_id.
    """
    manifest = load_batch_manifest()
    target_hash = None
    target_google_name = None

    if identifier in manifest:
        target_hash = identifier
        target_google_name = manifest[identifier].get("google_file_name")
    else:
        for f_hash, entry in manifest.items():
            if (
                entry.get("google_file_name") == identifier
                or entry.get("custom_id") == identifier
                or (identifier.startswith("files/") and entry.get("google_file_name") == identifier)
            ):
                target_hash = f_hash
                target_google_name = entry.get("google_file_name")
                break

    if not target_google_name and identifier.startswith("files/"):
        target_google_name = identifier

    remote_deleted = False
    if target_google_name:
        try:
            if not client:
                client = get_genai_client()
            client.files.delete(name=target_google_name)
            remote_deleted = True
        except Exception as e:
            if "404" in str(e) or "NOT_FOUND" in str(e):
                remote_deleted = True
            else:
                print(f"[Cache Cleanup] Warning deleting {target_google_name} from Google: {e}")

    if target_hash and target_hash in manifest:
        del manifest[target_hash]
        save_batch_manifest(manifest)

    return {
        "status": "deleted",
        "google_file_name": target_google_name or identifier,
        "remote_deleted": remote_deleted
    }


def clear_entire_batch_cache(delete_remote: bool = True) -> dict:
    """
    Purges all cached files from Google Cloud Files API and clears .batch_manifest.json.
    Sweeps client.files.list() on Google to ensure NO dangling files remain.
    """
    manifest = load_batch_manifest()
    deleted_count = 0
    client = None

    if delete_remote:
        try:
            client = get_genai_client()
        except Exception as e:
            print(f"[Cache Cleanup] Failed to get client: {e}")
            client = None

    if client:
        # 1. Delete all files tracked in manifest
        for f_hash, entry in manifest.items():
            g_name = entry.get("google_file_name")
            if g_name:
                try:
                    client.files.delete(name=g_name)
                    deleted_count += 1
                except Exception:
                    pass

        # 2. Sweep any remaining dangling files on Google Cloud
        try:
            remote_files = list(client.files.list())
            for rf in remote_files:
                try:
                    client.files.delete(name=rf.name)
                    deleted_count += 1
                except Exception:
                    pass
        except Exception as e:
            print(f"[Cache Cleanup] Notice during Google files sweep: {e}")

    save_batch_manifest({})
    return {
        "status": "cleared",
        "deleted_count": deleted_count,
        "message": f"کش با موفقیت پاکسازی شد ({deleted_count} فایل از سرورهای گوگل حذف شد)."
    }


def prune_batch_manifest(delete_remote: bool = True) -> dict:
    """
    Removes expired cached files from .batch_manifest.json and deletes them from Google Cloud.
    """
    manifest = load_batch_manifest()
    now_ts = time.time()
    pruned = 0
    clean_manifest = {}
    client = None

    if delete_remote:
        try:
            client = get_genai_client()
        except Exception:
            client = None

    for file_hash, entry in manifest.items():
        if entry.get("expires_at", 0) > now_ts:
            clean_manifest[file_hash] = entry
        else:
            pruned += 1
            g_name = entry.get("google_file_name")
            if client and g_name:
                try:
                    client.files.delete(name=g_name)
                except Exception:
                    pass

    save_batch_manifest(clean_manifest)
    return {"pruned_count": pruned, "remaining_count": len(clean_manifest)}


def sync_batch_manifest_with_cloud() -> dict:
    """
    Discovers all active files directly on Google Cloud Files API (client.files.list()),
    prunes dead records, imports dangling cloud files with parsed stem/chunk info,
    and updates .batch_manifest.json.
    """
    manifest = load_batch_manifest()
    now_ts = time.time()
    try:
        client = get_genai_client()
        cloud_files = list(client.files.list())
    except Exception as e:
        return {"status": "error", "error": str(e), "manifest_count": len(manifest)}

    cloud_by_name = {f.name: f for f in cloud_files}

    # 1. Prune manifest entries that no longer exist on Google Cloud
    hashes_to_remove = []
    for f_hash, entry in manifest.items():
        g_name = entry.get("google_file_name")
        if g_name and g_name not in cloud_by_name:
            hashes_to_remove.append(f_hash)

    for h in hashes_to_remove:
        del manifest[h]

    # 2. Add or enrich cloud files into manifest
    known_google_names = {entry.get("google_file_name") for entry in manifest.values()}
    discovered_count = 0

    for cf in cloud_files:
        if cf.name not in known_google_names:
            discovered_count += 1
            d_name = cf.display_name or ""
            stem = "فایل رهاشده"
            chunk_idx = 0
            file_hash = cf.name.replace("files/", "cloud_")

            if d_name.startswith("unitranscript__"):
                parts = d_name.split("__")
                if len(parts) >= 3:
                    stem = parts[1]
                    chk_str = parts[2]
                    if chk_str.startswith("chk"):
                        try:
                            chunk_idx = int(chk_str[3:])
                        except Exception:
                            pass
                if len(parts) >= 4:
                    file_hash = parts[3]

            manifest[file_hash] = {
                "google_file_name": cf.name,
                "google_file_uri": getattr(cf, "uri", ""),
                "local_path": cf.name,
                "stem": stem,
                "chunk_index": chunk_idx,
                "chunk_name": f"chunk_{chunk_idx:03d}.m4a",
                "custom_id": f"{stem}__chk{chunk_idx:03d}",
                "source_audio": f"{stem}.m4a",
                "display_name": d_name,
                "uploaded_at": now_ts,
                "expires_at": now_ts + (48 * 3600)
            }

    save_batch_manifest(manifest)
    return {
        "status": "synced",
        "cloud_files_count": len(cloud_files),
        "pruned_dead_count": len(hashes_to_remove),
        "discovered_count": discovered_count,
        "manifest_count": len(manifest)
    }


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

    memory_data = load_lexicon_memory()

    # 1. Stage 0: Audio Conditioning & Slicing
    chunks_with_durations = run_stage0_audio_conditioning(audio_path, scratch_dir, segment_time_sec, logger=logger)
    total_chunks = len(chunks_with_durations)

    raw_chunks_accum = []
    polished_chunks_accum = []
    chunk_timings_for_srt = []

    cumulative_offset = 0.0
    total_learned_in_session = 0
    chunk_execution_summary = []

    # Per-file sticky model pools & cursors (reset automatically for every new file)
    stage1_pool = build_ordered_model_pool(model_resolved, STAGE1_FALLBACK_POOL)
    stage1_cursor = 0
    stage2_primary = DEFAULT_MODEL if "transcribe" in model_resolved else model_resolved
    stage2_pool = build_ordered_model_pool(stage2_primary, STAGE2_FALLBACK_POOL)
    stage2_cursor = 0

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
                        raw_text,
                        course_resolved,
                        model_name=stage2_primary,
                        dry_run=dry_run,
                        logger=logger,
                        candidate_pool=stage2_pool,
                        start_index=stage2_cursor,
                    )
                    if s2_model in stage2_pool:
                        stage2_cursor = stage2_pool.index(s2_model)
                    with open(polished_cache, "w", encoding="utf-8") as f:
                        f.write(polished_text)
        else:
            # Stage 1: Multimodal Acoustic Capture
            raw_text, s1_model = execute_stage1_chunk(
                chunk_file,
                course_resolved,
                memory_data,
                model_name=stage1_pool[0],
                dry_run=dry_run,
                logger=logger,
                candidate_pool=stage1_pool,
                start_index=stage1_cursor,
            )
            if s1_model in stage1_pool:
                stage1_cursor = stage1_pool.index(s1_model)
            with open(raw_cache, "w", encoding="utf-8") as f:
                f.write(raw_text)

            polished_text = ""
            s2_model = "disabled"
            audit_json = []

            # Stage 2: (Optional) Academic Polish & Audit
            if do_polish:
                polished_text, audit_json, s2_model = execute_stage2_chunk(
                    raw_text,
                    course_resolved,
                    model_name=stage2_primary,
                    dry_run=dry_run,
                    logger=logger,
                    candidate_pool=stage2_pool,
                    start_index=stage2_cursor,
                )
                if s2_model in stage2_pool:
                    stage2_cursor = stage2_pool.index(s2_model)
                with open(polished_cache, "w", encoding="utf-8") as f:
                    f.write(polished_text)
                with open(audit_cache, "w", encoding="utf-8") as f:
                    json.dump(audit_json, f, ensure_ascii=False, indent=2)

                learned_count = update_lexicon_with_audits(
                    None, course_resolved, audit_json, lecture_id, logger=logger
                )
                total_learned_in_session += learned_count
                memory_data = load_lexicon_memory()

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
        help=f"Target course: auto (default) or any configured ID/alias ({', '.join(get_course_ids())})"
    )
    parser.add_argument(
        "-m", "--model",
        default=get_default_model(),
        help="Primary model or alias (defaults to models_config.json default_model)"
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
        "--clean-cache",
        action="store_true",
        help="Purge all cached audio assets from Google Cloud and reset local manifest"
    )
    parser.add_argument(
        "--prune-cache",
        action="store_true",
        help="Delete expired audio assets from Google Cloud and prune local manifest"
    )
    parser.add_argument(
        "--sync-cache",
        action="store_true",
        help="Sync and discover active files directly from Google Cloud Files API"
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

    # Cache Management CLI Handlers
    if args.clean_cache:
        res = clear_entire_batch_cache()
        print(f"[Cache Cleanup] {res['message']}")
        return

    if args.prune_cache:
        res = prune_batch_manifest()
        print(f"[Cache Prune] Pruned {res['pruned_count']} expired item(s). {res['remaining_count']} remaining.")
        return

    if args.sync_cache:
        res = sync_batch_manifest_with_cloud()
        print(f"[Cache Sync] Status: {res.get('status')} | Cloud files: {res.get('cloud_files_count', 0)} | Discovered: {res.get('discovered_count', 0)} | Manifest entries: {res.get('manifest_count', 0)}")
        return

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
