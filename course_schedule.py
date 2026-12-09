#!/usr/bin/env python3
"""
course_schedule.py - Flexible Academic Course Schedule, Calendar & Attendance Store

Supports:
- Dual calendar systems: Gregorian (ISO-8601) and Persian Solar Hijri (Jalali)
- Configurable week start day (Monday, Sunday, Saturday) and IANA timezone
- Editable semester boundaries AND optional per-course start/end dates
- Flexible schedule modes: weekly, biweekly, ad_hoc (custom dates), and undated
- Collision-free same-day multi-slot session keys (backward-compatible single-slot keys)
- Headless-safe audio deletion (OS Recycle Bin with automatic DATA_DIR/.trash fallback)
"""

import datetime
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

try:
    import send2trash
except Exception:  # pragma: no cover
    send2trash = None

import config_loader
from bootstrap_lexicon import atomic_save_json
from config_loader import COURSE_SCHEDULE_PATH, load_app_config, load_courses_config
from jalali_utils import (
    PERSIAN_MONTH_NAMES,
    format_jalali_date,
    get_current_jalali_date,
    get_jalali_day_of_week,
    get_persian_day_name,
    gregorian_to_jalali,
    jalali_to_gregorian,
    parse_jalali_string,
    to_latin_digits,
    to_persian_digits,
)

SCHEDULE_FILE_PATH = COURSE_SCHEDULE_PATH
_SCHEDULE_MUTEX = threading.Lock()

# Canonical slot day index: Saturday=0, Sunday=1, Monday=2, Tuesday=3, Wednesday=4, Thursday=5, Friday=6
ENGLISH_DAY_NAMES = [
    "Saturday",
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
]
ENGLISH_MONTH_SHORT = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]
VALID_SCHEDULE_MODES = {"weekly", "biweekly", "ad_hoc", "undated"}
VALID_CALENDAR_SYSTEMS = {"gregorian", "jalali"}
VALID_WEEK_STARTS = {"mon", "sun", "sat"}


def get_today_in_tz(tz_name: Optional[str] = None) -> datetime.date:
    """Returns today's calendar date in the configured IANA timezone (fallback: local date)."""
    if tz_name and ZoneInfo is not None:
        try:
            return datetime.datetime.now(ZoneInfo(str(tz_name).strip())).date()
        except Exception:
            pass
    return datetime.date.today()


def parse_any_date(date_str: Optional[str]) -> Optional[datetime.date]:
    """
    Parses either Gregorian ISO-8601 (`YYYY-MM-DD`, year >= 1700)
    or Jalali (`YYYY-MM-DD` / `YYYY/MM/DD`, year < 1700) into `datetime.date`.
    """
    if not date_str:
        return None
    clean = to_latin_digits(str(date_str).strip()).replace("/", "-")
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", clean)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        if y < 1700:
            gy, gm, gd = jalali_to_gregorian(y, mo, d)
            return datetime.date(gy, gm, gd)
        return datetime.date(y, mo, d)
    except Exception:
        return None


def date_to_calendar_str(dt: datetime.date, calendar_system: str = "gregorian") -> str:
    """Formats a `datetime.date` as `YYYY-MM-DD` in either Gregorian or Jalali."""
    if str(calendar_system).lower() == "jalali":
        jy, jm, jd = gregorian_to_jalali(dt.year, dt.month, dt.day)
        return f"{jy:04d}-{jm:02d}-{jd:02d}"
    return dt.isoformat()


def format_display_date(
    dt: datetime.date,
    calendar_system: str = "gregorian",
    ui_language: str = "en",
) -> str:
    """Human-readable display date according to active calendar system and UI language."""
    if str(calendar_system).lower() == "jalali":
        jy, jm, jd = gregorian_to_jalali(dt.year, dt.month, dt.day)
        return format_jalali_date(jy, jm, jd, localized_digits=(ui_language == "fa"))
    if ui_language == "fa":
        return to_persian_digits(dt.strftime("%Y/%m/%d"))
    return f"{ENGLISH_MONTH_SHORT[dt.month - 1]} {dt.day}, {dt.year}"


def get_day_index_sat0(dt: datetime.date) -> int:
    """Returns Saturday=0 .. Friday=6 weekday index for any Gregorian date."""
    # Python weekday(): Monday=0 .. Sunday=6 -> Saturday=5
    return (dt.weekday() + 2) % 7


def get_localized_day_name(day_idx_sat0: int, ui_language: str = "en") -> str:
    """Returns localized day name for Saturday=0..Friday=6."""
    idx = int(day_idx_sat0) % 7
    if ui_language == "fa":
        return get_persian_day_name(idx)
    return ENGLISH_DAY_NAMES[idx]


def get_week_bounds(dt: datetime.date, week_start_day: str = "mon") -> Tuple[datetime.date, datetime.date]:
    """Returns (week_start_date, week_end_date) for `mon`, `sun`, or `sat` week starts."""
    ws = str(week_start_day or "mon").lower()
    py_wd = dt.weekday()  # Mon=0 .. Sun=6
    if ws == "sat":
        offset = (py_wd + 2) % 7
    elif ws == "sun":
        offset = (py_wd + 1) % 7
    else:  # mon
        offset = py_wd
    start = dt - datetime.timedelta(days=offset)
    return start, start + datetime.timedelta(days=6)


def format_week_label(
    week_num: int,
    week_start: datetime.date,
    week_end: datetime.date,
    calendar_system: str = "gregorian",
    ui_language: str = "en",
) -> str:
    """Formats a localized week accordion label for Gregorian or Jalali."""
    if str(calendar_system).lower() == "jalali":
        sjy, sjm, sjd = gregorian_to_jalali(week_start.year, week_start.month, week_start.day)
        ejy, ejm, ejd = gregorian_to_jalali(week_end.year, week_end.month, week_end.day)
        if ui_language == "fa":
            if sjm == ejm:
                return f"هفته {week_num}: {sjd} الی {ejd} {PERSIAN_MONTH_NAMES[sjm - 1]} {sjy}"
            return f"هفته {week_num}: {sjd} {PERSIAN_MONTH_NAMES[sjm - 1]} الی {ejd} {PERSIAN_MONTH_NAMES[ejm - 1]} {sjy}"
        return f"Week {week_num}: {sjy:04d}/{sjm:02d}/{sjd:02d} – {ejy:04d}/{ejm:02d}/{ejd:02d}"

    s_mon = ENGLISH_MONTH_SHORT[week_start.month - 1]
    e_mon = ENGLISH_MONTH_SHORT[week_end.month - 1]
    if ui_language == "fa":
        return f"هفته {to_persian_digits(str(week_num))}: {week_start.isoformat()} تا {week_end.isoformat()}"
    if week_start.month == week_end.month:
        return f"Week {week_num}: {s_mon} {week_start.day} – {week_end.day}, {week_start.year}"
    return f"Week {week_num}: {s_mon} {week_start.day} – {e_mon} {week_end.day}, {week_end.year}"


def get_default_course_schedule() -> dict:
    """Returns a calendar-aware default semester schedule seed."""
    app_cfg = load_app_config()
    cal = str(app_cfg.get("calendar_system", "gregorian")).lower()
    week_start = str(app_cfg.get("week_start_day", "sat" if cal == "jalali" else "mon")).lower()
    tz = str(app_cfg.get("timezone", "Asia/Tehran" if cal == "jalali" else "UTC"))
    courses_cfg = load_courses_config()

    if cal == "jalali":
        jy, _jm, _jd = get_current_jalali_date()
        semester = {
            "name": f"نیم‌سال اول {jy}-{jy + 1}",
            "start_date": f"{jy}-07-01",
            "end_date": f"{jy}-10-30",
            "calendar_system": "jalali",
            "week_start_day": week_start,
            "timezone": tz,
        }
    else:
        today = get_today_in_tz(tz)
        y = today.year
        semester = {
            "name": f"Semester {y}",
            "start_date": f"{y}-09-01",
            "end_date": f"{y}-12-20",
            "calendar_system": "gregorian",
            "week_start_day": week_start,
            "timezone": tz,
        }

    return {
        "version": "2.0",
        "semester": semester,
        "courses": list(courses_cfg.get("default_schedule_courses", [])),
        "session_overrides": {},
        "session_audio_links": {},
    }


def load_course_schedule(file_path: Optional[Path] = None) -> dict:
    """Loads schedule from disk, seeding defaults if missing."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    if not resolved.exists():
        data = get_default_course_schedule()
        atomic_save_json(data, resolved)
        return data

    try:
        with open(resolved, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        data = get_default_course_schedule()
        atomic_save_json(data, resolved)
        return data


def save_course_schedule(data: dict, file_path: Optional[Path] = None) -> None:
    """Saves schedule safely to disk using atomic replacement."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    atomic_save_json(data, resolved)


def update_semester_settings(payload: Dict[str, Any], file_path: Optional[Path] = None) -> dict:
    """Updates semester name, start/end dates, calendar_system, week_start_day, and timezone."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        sem = data.setdefault("semester", {})
        if "name" in payload and str(payload["name"]).strip():
            sem["name"] = str(payload["name"]).strip()
        if "calendar_system" in payload:
            cal = str(payload["calendar_system"]).strip().lower()
            if cal not in VALID_CALENDAR_SYSTEMS:
                raise ValueError(f"Unsupported calendar_system: {cal}")
            prev_cal = str(sem.get("calendar_system", "")).strip().lower()
            sem["calendar_system"] = cal
            # Auto-convert stored dates when switching calendar system without explicit new dates
            if prev_cal and prev_cal != cal:
                if "start_date" not in payload or not str(payload.get("start_date", "")).strip():
                    s_dt_conv = parse_any_date(sem.get("start_date"))
                    if s_dt_conv:
                        sem["start_date"] = date_to_calendar_str(s_dt_conv, cal)
                if "end_date" not in payload or not str(payload.get("end_date", "")).strip():
                    e_dt_conv = parse_any_date(sem.get("end_date"))
                    if e_dt_conv:
                        sem["end_date"] = date_to_calendar_str(e_dt_conv, cal)
                for c in data.get("courses", []):
                    for k in ("start_date", "end_date"):
                        dt_c = parse_any_date(c.get(k))
                        if dt_c:
                            c[k] = date_to_calendar_str(dt_c, cal)
                    for cd in c.get("custom_dates", []) or []:
                        if isinstance(cd, dict):
                            dt_cd = parse_any_date(cd.get("date"))
                            if dt_cd:
                                cd["date"] = date_to_calendar_str(dt_cd, cal)
        if "week_start_day" in payload:
            ws = str(payload["week_start_day"]).strip().lower()
            if ws not in VALID_WEEK_STARTS:
                raise ValueError(f"Unsupported week_start_day: {ws}")
            sem["week_start_day"] = ws
        if "timezone" in payload and str(payload["timezone"]).strip():
            tz = str(payload["timezone"]).strip()
            if ZoneInfo is not None:
                try:
                    ZoneInfo(tz)
                except Exception:
                    raise ValueError(f"Invalid IANA timezone: {tz}")
            sem["timezone"] = tz
        if "start_date" in payload and str(payload["start_date"]).strip():
            s_raw = str(payload["start_date"]).strip()
            if parse_any_date(s_raw) is None:
                raise ValueError(f"Invalid semester start_date: {s_raw}")
            sem["start_date"] = s_raw
        if "end_date" in payload and str(payload["end_date"]).strip():
            e_raw = str(payload["end_date"]).strip()
            if parse_any_date(e_raw) is None:
                raise ValueError(f"Invalid semester end_date: {e_raw}")
            sem["end_date"] = e_raw

        s_dt = parse_any_date(sem.get("start_date"))
        e_dt = parse_any_date(sem.get("end_date"))
        if s_dt and e_dt and s_dt > e_dt:
            raise ValueError("Semester start_date must be on or before end_date.")

        save_course_schedule(data, resolved)
        return data


def find_linked_course_for_audio(filename: str, file_path: Optional[Path] = None) -> Optional[str]:
    """
    Read-only lookup checking whether an audio filename is linked to a course session
    in `course_schedule.json` (`session_audio_links`). Never creates or writes files.
    Uses exact match first, then case-insensitive fallback for Windows filenames.
    """
    if not filename:
        return None
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    if not resolved.exists():
        return None

    try:
        with open(resolved, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None

    links = data.get("session_audio_links", {})
    if not isinstance(links, dict):
        return None

    target_name = Path(filename).name
    target_lower = target_name.lower()

    ci_match: Optional[str] = None
    for session_key, files in links.items():
        if not isinstance(files, list):
            continue
        course_id = str(session_key).split(":", 1)[0].strip()
        if not course_id:
            continue
        for linked in files:
            linked_name = Path(str(linked)).name
            if linked_name == target_name:
                return course_id
            if ci_match is None and linked_name.lower() == target_lower:
                ci_match = course_id
    return ci_match


def format_model_display_name(model_str: Optional[str]) -> str:
    """Provides a clean, human-readable display name for AI models."""
    if not model_str:
        lang = str(load_app_config().get("ui_language", "en")).lower()
        return "هوش مصنوعی نامشخص" if lang == "fa" else "Unknown AI Model"
    m = model_str.strip()
    m_lower = m.lower()
    if "gemini-3-flash" in m_lower or "gemini-3.0-flash" in m_lower:
        return "Gemini 3 Flash"
    if "gemini-3.8-flash" in m_lower:
        return "Gemini 3.8 Flash"
    if "gemini-2.5-flash-lite" in m_lower:
        return "Gemini 2.5 Flash Lite"
    if "gemini-2.5-flash" in m_lower:
        return "Gemini 2.5 Flash"
    if "gemini-2.5-pro" in m_lower:
        return "Gemini 2.5 Pro"
    if "gemini-1.5-flash" in m_lower:
        return "Gemini 1.5 Flash"
    if "gemini-1.5-pro" in m_lower:
        return "Gemini 1.5 Pro"
    if "whisper" in m_lower or "large-v3" in m_lower:
        return f"Whisper ({m})"
    if "gemini" in m_lower:
        clean = m.split("/")[-1].replace("-preview", "").replace("_", " ").replace("-", " ").title()
        return clean
    return m


def get_transcript_metadata(
    stem: str,
    output_root: Path = Path("output")
) -> dict:
    """
    Inspects output/<stem>/ directory to extract deliverable presence, AI model,
    completion timestamp, word count, and subtitles availability.
    """
    clean_stem = Path(stem).stem
    lecture_dir = output_root / clean_stem
    if not lecture_dir.exists() and (output_root / stem).exists():
        lecture_dir = output_root / stem
        clean_stem = stem

    raw_file = lecture_dir / f"{clean_stem}_raw.txt"
    if not raw_file.exists() or raw_file.stat().st_size < 50:
        return {
            "is_transcribed": False,
            "stem": clean_stem,
            "model": None,
            "model_display": None,
            "completed_at": None,
            "completed_at_jalali": None,
            "completed_at_jalali_date": None,
            "completed_at_display": None,
            "word_count": 0,
            "char_count": 0,
            "has_srt": False,
            "raw_size": 0,
        }

    raw_stat = raw_file.stat()
    raw_size = raw_stat.st_size
    srt_file = lecture_dir / f"{clean_stem}.srt"
    has_srt = srt_file.exists() and srt_file.stat().st_size > 0

    log_file = lecture_dir / f"{clean_stem}_transcription.log"
    model_name = None
    completed_dt = None
    logged_words = None

    if log_file.exists():
        try:
            log_content = log_file.read_text(encoding="utf-8")
            for line in log_content.splitlines():
                line_str = line.strip()
                if line_str.startswith("Transcription completed on"):
                    ts_str = line_str.replace("Transcription completed on", "").strip()
                    try:
                        completed_dt = datetime.datetime.fromisoformat(ts_str)
                    except Exception:
                        pass
                elif line_str.startswith("Model:"):
                    model_name = line_str.replace("Model:", "").strip()
                elif line_str.startswith("Total Words:"):
                    try:
                        logged_words = int(line_str.replace("Total Words:", "").strip())
                    except Exception:
                        pass
        except Exception:
            pass

    if completed_dt is None:
        completed_dt = datetime.datetime.fromtimestamp(raw_stat.st_mtime)

    if not model_name or logged_words is None:
        try:
            with open(raw_file, "r", encoding="utf-8") as rf:
                raw_text_sample = rf.read(4000)
            if not model_name:
                m_match = re.search(r'model:\s*["\']?([^"\'\n\r]+)["\']?', raw_text_sample, re.IGNORECASE)
                if m_match:
                    model_name = m_match.group(1).strip()
                elif 'pipeline: "api_two_stage_gemini"' in raw_text_sample:
                    model_name = "gemini-2.5-flash"
        except Exception:
            pass

    if not model_name:
        model_name = "Gemini"

    if logged_words is not None:
        word_count = logged_words
    else:
        try:
            full_text = raw_file.read_text(encoding="utf-8")
            if full_text.startswith("---"):
                parts = full_text.split("---", 2)
                body = parts[2] if len(parts) >= 3 else full_text
            else:
                body = full_text
            word_count = len(body.split())
        except Exception:
            word_count = max(1, raw_size // 10)

    jy, jm, jd = gregorian_to_jalali(completed_dt.year, completed_dt.month, completed_dt.day)
    time_str = completed_dt.strftime("%H:%M")
    jalali_date_str = f"{jy:04d}/{jm:02d}/{jd:02d}"
    jalali_datetime_formatted = to_persian_digits(f"{jalali_date_str} {time_str}")
    jalali_date_formatted = to_persian_digits(jalali_date_str)

    app_cfg = load_app_config()
    cal_sys = str(app_cfg.get("calendar_system", "gregorian")).lower()
    ui_lang = str(app_cfg.get("ui_language", "en")).lower()
    if cal_sys == "jalali":
        completed_display = jalali_datetime_formatted if ui_lang == "fa" else f"{jalali_date_str} {time_str}"
    else:
        completed_display = completed_dt.strftime("%Y-%m-%d %H:%M")

    return {
        "is_transcribed": True,
        "stem": clean_stem,
        "model": model_name,
        "model_display": format_model_display_name(model_name),
        "completed_at": completed_dt.isoformat(),
        "completed_at_jalali": jalali_datetime_formatted,
        "completed_at_jalali_date": jalali_date_formatted,
        "completed_at_display": completed_display,
        "word_count": word_count,
        "char_count": raw_size,
        "has_srt": has_srt,
        "raw_size": raw_size,
    }


def _lookup_session_dict(mapping: dict, primary_key: str, alt_keys: Optional[List[str]] = None) -> Any:
    if primary_key in mapping:
        return mapping[primary_key]
    for ak in (alt_keys or []):
        if ak in mapping:
            return mapping[ak]
    return None


def compute_session_state(
    session_key: str,
    jalali_date_str: str,
    schedule_data: dict,
    output_root: Path = Path("output"),
    voice_root: Path = Path("Voice"),
    today: Optional[datetime.date] = None,
    alt_keys: Optional[List[str]] = None,
) -> dict:
    """
    Evaluates the deterministic state of a course session slot.
    Accepts either Jalali (`1405-07-01`) or ISO-8601 (`2026-09-01`) in `jalali_date_str`.
    """
    overrides = schedule_data.get("session_overrides", {})
    override_entry = _lookup_session_dict(overrides, session_key, alt_keys)
    if isinstance(override_entry, dict) and override_entry.get("status") == "cancelled":
        return {
            "state": "Cancelled / Off",
            "reason": override_entry.get("reason", "Cancelled / Holiday"),
            "audio_files": [],
            "audio_details": [],
            "transcripts_ready": [],
            "can_delete_audio": False,
        }

    session_dt = parse_any_date(jalali_date_str)
    if session_dt is None:
        jy, jm, jd = parse_jalali_string(jalali_date_str)
        gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
        session_dt = datetime.date(gy, gm, gd)

    ref_today = today if today is not None else datetime.date.today()

    links_map = schedule_data.get("session_audio_links", {})
    linked_files = _lookup_session_dict(links_map, session_key, alt_keys) or []

    if session_dt > ref_today and not linked_files:
        return {
            "state": "Upcoming",
            "reason": "Upcoming session",
            "audio_files": [],
            "audio_details": [],
            "transcripts_ready": [],
            "can_delete_audio": False,
        }

    if not linked_files:
        return {
            "state": "Missing Recording",
            "reason": "Session elapsed with no linked recording",
            "audio_files": [],
            "audio_details": [],
            "transcripts_ready": [],
            "can_delete_audio": False,
        }

    transcripts_ready = []
    pending_stems = []
    audio_details = []

    for audio_name in linked_files:
        stem = Path(audio_name).stem
        target_raw = output_root / stem / f"{stem}_raw.txt"
        target_srt = output_root / stem / f"{stem}.srt"
        meta = get_transcript_metadata(stem, output_root)

        is_ready = bool(meta.get("is_transcribed"))
        audio_details.append({
            "filename": audio_name,
            "stem": stem,
            "is_transcribed": is_ready,
            "model": meta.get("model") if is_ready else None,
            "model_display": meta.get("model_display") if is_ready else None,
            "completed_at": meta.get("completed_at") if is_ready else None,
            "completed_at_jalali": meta.get("completed_at_jalali") if is_ready else None,
            "completed_at_jalali_date": meta.get("completed_at_jalali_date") if is_ready else None,
            "completed_at_display": meta.get("completed_at_display") if is_ready else None,
            "word_count": meta.get("word_count", 0) if is_ready else 0,
        })

        if is_ready:
            transcripts_ready.append({
                "audio_name": audio_name,
                "stem": stem,
                "raw_path": str(target_raw),
                "srt_path": str(target_srt) if target_srt.exists() else None,
                "model": meta.get("model"),
                "model_display": meta.get("model_display"),
                "completed_at": meta.get("completed_at"),
                "completed_at_jalali": meta.get("completed_at_jalali"),
                "completed_at_jalali_date": meta.get("completed_at_jalali_date"),
                "completed_at_display": meta.get("completed_at_display"),
                "word_count": meta.get("word_count", 0),
            })
        else:
            pending_stems.append(stem)

    all_done = (len(transcripts_ready) == len(linked_files)) and (len(linked_files) > 0)
    final_state = "Recorded & Transcribed" if all_done else "Pending Processing"

    return {
        "state": final_state,
        "audio_files": linked_files,
        "audio_details": audio_details,
        "transcripts_ready": transcripts_ready,
        "pending_stems": pending_stems,
        "can_delete_audio": all_done,
    }


def get_all_semester_sessions(
    schedule_data: Optional[dict] = None,
    output_root: Path = Path("output"),
    voice_root: Path = Path("Voice"),
    include_far_future: bool = False,
    max_future_days: int = 7,
    calendar_system: Optional[str] = None,
    week_start_day: Optional[str] = None,
    ui_language: Optional[str] = None,
    timezone_name: Optional[str] = None,
) -> List[dict]:
    """
    Computes scheduled session instances across semester and per-course date bounds.
    Supports Gregorian and Jalali calendars, custom week start days, per-course start/end dates,
    weekly/biweekly/ad_hoc/undated schedule modes, custom makeup dates, and collision-free
    multi-slot same-day session keys.
    """
    if schedule_data is None:
        schedule_data = load_course_schedule()

    app_cfg = load_app_config()
    semester = schedule_data.get("semester", {})

    # Determine active calendar, week start, language, and timezone
    raw_start = semester.get("start_date", "")
    raw_end = semester.get("end_date", "")
    inferred_cal = "jalali" if (raw_start and re.match(r"^1[34]\d\d[-/]", str(raw_start).strip())) else app_cfg.get("calendar_system", "gregorian")
    cal_sys = str(calendar_system or semester.get("calendar_system") or inferred_cal).lower()
    if cal_sys not in VALID_CALENDAR_SYSTEMS:
        cal_sys = "gregorian"

    ws_day = str(
        week_start_day
        or semester.get("week_start_day")
        or app_cfg.get("week_start_day")
        or ("sat" if cal_sys == "jalali" else "mon")
    ).lower()
    if ws_day not in VALID_WEEK_STARTS:
        ws_day = "sat" if cal_sys == "jalali" else "mon"

    lang = str(ui_language or app_cfg.get("ui_language") or ("fa" if cal_sys == "jalali" else "en")).lower()
    tz_name = str(timezone_name or semester.get("timezone") or app_cfg.get("timezone") or "UTC")
    today = get_today_in_tz(tz_name)

    sem_start = parse_any_date(raw_start)
    sem_end = parse_any_date(raw_end)
    if sem_start is None or sem_end is None:
        sem_start = datetime.date(today.year, 9, 1)
        sem_end = datetime.date(today.year, 12, 20)

    courses = schedule_data.get("courses", [])

    # Pre-resolve per-course bounds and expand overall iteration window if any course extends beyond semester
    course_meta_list = []
    iter_start = sem_start
    iter_end = sem_end

    for c in courses:
        mode = str(c.get("schedule_mode", "weekly") or "weekly").lower()
        if mode not in VALID_SCHEDULE_MODES:
            mode = "weekly"
        c_start = parse_any_date(c.get("start_date")) or sem_start
        c_end = parse_any_date(c.get("end_date")) or sem_end
        if c_start < iter_start:
            iter_start = c_start
        if c_end > iter_end:
            iter_end = c_end

        custom_by_date: Dict[datetime.date, List[dict]] = {}
        for cd in c.get("custom_dates", []) or []:
            if not isinstance(cd, dict):
                continue
            dt_val = parse_any_date(cd.get("date"))
            if dt_val is None:
                continue
            if dt_val < iter_start:
                iter_start = dt_val
            if dt_val > iter_end:
                iter_end = dt_val
            custom_by_date.setdefault(dt_val, []).append(cd)

        course_meta_list.append({
            "course": c,
            "mode": mode,
            "start": c_start,
            "end": c_end,
            "parity": int(c.get("week_parity", 0) or 0) % 2,
            "custom_by_date": custom_by_date,
        })

    sessions: List[dict] = []
    current = iter_start
    delta_day = datetime.timedelta(days=1)

    while current <= iter_end:
        delta_days = (current - today).days
        is_past = delta_days < 0
        is_today = delta_days == 0
        is_future_week = (0 <= delta_days <= max_future_days)
        is_far_future = delta_days > max_future_days

        if not include_far_future and is_far_future:
            current += delta_day
            continue

        day_of_week = get_day_index_sat0(current)
        iso_str = current.isoformat()
        cur_jy, cur_jm, cur_jd = format_jalali_tuple(current)
        jalali_str = f"{cur_jy:04d}-{cur_jm:02d}-{cur_jd:02d}"
        key_date_str = jalali_str if cal_sys == "jalali" else iso_str
        alt_date_str = iso_str if cal_sys == "jalali" else jalali_str

        week_start_dt, week_end_dt = get_week_bounds(current, ws_day)
        sem_week_start_dt, _ = get_week_bounds(sem_start, ws_day)
        week_num = max(1, (week_start_dt - sem_week_start_dt).days // 7 + 1)
        week_key = date_to_calendar_str(week_start_dt, cal_sys)
        week_end_key = date_to_calendar_str(week_end_dt, cal_sys)
        is_current_week = (week_start_dt <= today <= week_end_dt)
        is_next_week = (week_start_dt <= (today + datetime.timedelta(days=7)) <= week_end_dt and not is_current_week)
        week_label = format_week_label(week_num, week_start_dt, week_end_dt, cal_sys, lang)
        display_date = format_display_date(current, cal_sys, lang)
        day_name = get_localized_day_name(day_of_week, lang)

        for meta in course_meta_list:
            c = meta["course"]
            mode = meta["mode"]
            c_start = meta["start"]
            c_end = meta["end"]

            day_instances: List[dict] = []

            # 1. Recurring slots (weekly / biweekly) within per-course date bounds
            if mode in ("weekly", "biweekly") and (c_start <= current <= c_end):
                include_week = True
                if mode == "biweekly":
                    week_delta = (current - c_start).days // 7
                    include_week = (week_delta % 2) == meta["parity"]
                if include_week:
                    matching_slots = [s for s in c.get("slots", []) if s.get("day") == day_of_week]
                    for s in matching_slots:
                        day_instances.append({
                            "start_time": s.get("start_time", "09:00"),
                            "end_time": s.get("end_time", "10:30"),
                            "is_custom": False,
                            "custom_label": "",
                        })

            # 2. Explicit custom/ad-hoc dates (works for ad_hoc, undated, or makeup sessions on any course)
            for cd in meta["custom_by_date"].get(current, []):
                day_instances.append({
                    "start_time": str(cd.get("start_time", "09:00")).strip() or "09:00",
                    "end_time": str(cd.get("end_time", "10:30")).strip() or "10:30",
                    "is_custom": True,
                    "custom_label": str(cd.get("label", "")).strip(),
                })

            multi_same_day = len(day_instances) > 1
            for inst in day_instances:
                st = inst["start_time"]
                if multi_same_day:
                    session_key = f"{c['id']}:{key_date_str}@{st}"
                    alt_keys = [f"{c['id']}:{alt_date_str}@{st}"]
                else:
                    session_key = f"{c['id']}:{key_date_str}"
                    alt_keys = [f"{c['id']}:{alt_date_str}"]

                state_info = compute_session_state(
                    session_key=session_key,
                    jalali_date_str=iso_str,
                    schedule_data=schedule_data,
                    output_root=output_root,
                    voice_root=voice_root,
                    today=today,
                    alt_keys=alt_keys,
                )

                sessions.append({
                    "session_key": session_key,
                    "course_id": c["id"],
                    "course_title": c["title"],
                    "course_color": c.get("color", "#3b82f6"),
                    "instructor": c.get("instructor", ""),
                    "schedule_mode": mode,
                    "is_custom_session": inst["is_custom"],
                    "custom_label": inst["custom_label"],
                    "calendar_system": cal_sys,
                    "iso_date": iso_str,
                    "display_date": display_date,
                    "jalali_date": key_date_str if cal_sys == "jalali" else iso_str,
                    "jalali_formatted": display_date,
                    "day_name": day_name,
                    "start_time": inst["start_time"],
                    "end_time": inst["end_time"],
                    "is_past": is_past,
                    "is_today": is_today,
                    "is_future_week": is_future_week,
                    "is_far_future": is_far_future,
                    "days_diff": delta_days,
                    "week_key": week_key,
                    "week_number": week_num,
                    "week_label": week_label,
                    "week_start_jalali": week_key,
                    "week_end_jalali": week_end_key,
                    "is_current_week": is_current_week,
                    "is_next_week": is_next_week,
                    **state_info,
                })
        current += delta_day

    return sessions


def format_jalali_tuple(gregorian_dt: datetime.date) -> Tuple[int, int, int]:
    """Helper to convert date to jalali tuple."""
    return gregorian_to_jalali(gregorian_dt.year, gregorian_dt.month, gregorian_dt.day)


def _build_session_key(course_id: str, date_str: str, session_key: Optional[str] = None) -> str:
    if session_key and ":" in str(session_key):
        return str(session_key).strip()
    return f"{course_id}:{date_str}"


def link_audio_to_session(
    course_id: str,
    date_jalali: str,
    audio_filenames: List[str],
    replace: bool = False,
    file_path: Optional[Path] = None,
    session_key: Optional[str] = None,
) -> dict:
    """Links one or more audio files to a course session with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        skey = _build_session_key(course_id, date_jalali, session_key)
        links = data.setdefault("session_audio_links", {})
        if replace:
            links[skey] = [f for f in audio_filenames if f]
        else:
            existing = links.get(skey, [])
            for f in audio_filenames:
                if f and f not in existing:
                    existing.append(f)
            links[skey] = existing
        save_course_schedule(data, resolved)
        return data


def unlink_audio_from_session(
    course_id: str,
    date_jalali: str,
    audio_filename: str,
    file_path: Optional[Path] = None,
    session_key: Optional[str] = None,
) -> dict:
    """Unlinks a specific audio file from a course session with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        skey = _build_session_key(course_id, date_jalali, session_key)
        links = data.setdefault("session_audio_links", {})
        if skey in links:
            links[skey] = [f for f in links[skey] if f != audio_filename]
            if not links[skey]:
                del links[skey]
        save_course_schedule(data, resolved)
        return data


def get_audio_file_assignments(
    schedule_data: Optional[dict] = None,
    file_path: Optional[Path] = None
) -> Dict[str, List[dict]]:
    """Returns mapping of audio filename -> list of assigned session metadata."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    if schedule_data is None:
        schedule_data = load_course_schedule(resolved)

    courses_map = {c["id"]: c.get("title", c["id"]) for c in schedule_data.get("courses", [])}
    links = schedule_data.get("session_audio_links", {})
    assignments: Dict[str, List[dict]] = {}

    for session_key, files in links.items():
        parts = session_key.split(":", 1)
        c_id = parts[0] if len(parts) > 0 else ""
        d_part = parts[1] if len(parts) > 1 else ""
        c_title = courses_map.get(c_id, c_id)

        for f in files:
            assignments.setdefault(f, []).append({
                "session_key": session_key,
                "course_id": c_id,
                "course_title": c_title,
                "date_jalali": d_part,
            })

    return assignments


def _sanitize_slots(raw_slots: Any) -> List[dict]:
    valid_slots = []
    for s in (raw_slots or []):
        if not isinstance(s, dict):
            continue
        try:
            day = int(s.get("day", 0))
        except (ValueError, TypeError):
            day = 0
        start_time = str(s.get("start_time", "08:00")).strip()
        end_time = str(s.get("end_time", "09:30")).strip()
        if 0 <= day <= 6 and start_time and end_time:
            valid_slots.append({
                "day": day,
                "start_time": start_time,
                "end_time": end_time,
            })
    return valid_slots


def _sanitize_custom_dates(raw_dates: Any) -> List[dict]:
    valid = []
    for cd in (raw_dates or []):
        if not isinstance(cd, dict):
            continue
        d_str = str(cd.get("date", "")).strip()
        if not d_str or parse_any_date(d_str) is None:
            continue
        valid.append({
            "date": d_str,
            "start_time": str(cd.get("start_time", "09:00")).strip() or "09:00",
            "end_time": str(cd.get("end_time", "10:30")).strip() or "10:30",
            "label": str(cd.get("label", "")).strip(),
        })
    return valid


def add_course(
    course_dict: Dict[str, Any],
    file_path: Optional[Path] = None
) -> dict:
    """Adds a new course with flexible timing/date bounds to the schedule with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        courses = data.setdefault("courses", [])

        raw_title = str(course_dict.get("title", "")).strip()
        if not raw_title:
            raise ValueError("Course title cannot be empty.")

        course_id = str(course_dict.get("id", "")).strip().lower()
        if not course_id:
            slug_seed = re.sub(r"[^\w\s-]", "", raw_title).strip().replace(" ", "_").lower()
            course_id = f"{slug_seed}_{int(datetime.datetime.now().timestamp())}" if slug_seed else f"course_{int(datetime.datetime.now().timestamp())}"

        if any(c.get("id") == course_id for c in courses):
            raise ValueError(f"Course with ID '{course_id}' already exists.")

        instructor = str(course_dict.get("instructor", "")).strip()
        color = str(course_dict.get("color", "#3b82f6")).strip() or "#3b82f6"

        schedule_mode = str(course_dict.get("schedule_mode", "weekly") or "weekly").strip().lower()
        if schedule_mode not in VALID_SCHEDULE_MODES:
            schedule_mode = "weekly"

        start_date = str(course_dict.get("start_date", "") or "").strip()
        end_date = str(course_dict.get("end_date", "") or "").strip()
        if start_date and parse_any_date(start_date) is None:
            raise ValueError(f"Invalid course start_date: {start_date}")
        if end_date and parse_any_date(end_date) is None:
            raise ValueError(f"Invalid course end_date: {end_date}")
        if start_date and end_date and parse_any_date(start_date) > parse_any_date(end_date):
            raise ValueError("Course start_date must be on or before end_date.")

        week_parity = int(course_dict.get("week_parity", 0) or 0) % 2
        valid_slots = _sanitize_slots(course_dict.get("slots", []))
        custom_dates = _sanitize_custom_dates(course_dict.get("custom_dates", []))

        new_course = {
            "id": course_id,
            "title": raw_title,
            "instructor": instructor,
            "color": color,
            "schedule_mode": schedule_mode,
            "start_date": start_date,
            "end_date": end_date,
            "week_parity": week_parity,
            "slots": valid_slots,
            "custom_dates": custom_dates,
        }

        courses.append(new_course)
        save_course_schedule(data, resolved)
        return data


def update_course(
    course_id: str,
    course_dict: Dict[str, Any],
    file_path: Optional[Path] = None
) -> dict:
    """Updates an existing course metadata, date bounds, schedule mode, and slots."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        courses = data.get("courses", [])

        target = None
        for c in courses:
            if c.get("id") == course_id:
                target = c
                break

        if target is None:
            raise ValueError(f"Course with ID '{course_id}' was not found.")

        if "title" in course_dict:
            raw_title = str(course_dict["title"]).strip()
            if not raw_title:
                raise ValueError("Course title cannot be empty.")
            target["title"] = raw_title

        if "instructor" in course_dict:
            target["instructor"] = str(course_dict["instructor"]).strip()

        if "color" in course_dict:
            col = str(course_dict["color"]).strip()
            if col:
                target["color"] = col

        if "schedule_mode" in course_dict:
            sm = str(course_dict["schedule_mode"] or "weekly").strip().lower()
            if sm in VALID_SCHEDULE_MODES:
                target["schedule_mode"] = sm

        if "week_parity" in course_dict:
            try:
                target["week_parity"] = int(course_dict["week_parity"] or 0) % 2
            except (ValueError, TypeError):
                pass

        if "start_date" in course_dict:
            sd = str(course_dict["start_date"] or "").strip()
            if sd and parse_any_date(sd) is None:
                raise ValueError(f"Invalid course start_date: {sd}")
            target["start_date"] = sd

        if "end_date" in course_dict:
            ed = str(course_dict["end_date"] or "").strip()
            if ed and parse_any_date(ed) is None:
                raise ValueError(f"Invalid course end_date: {ed}")
            target["end_date"] = ed

        sd_dt = parse_any_date(target.get("start_date"))
        ed_dt = parse_any_date(target.get("end_date"))
        if sd_dt and ed_dt and sd_dt > ed_dt:
            raise ValueError("Course start_date must be on or before end_date.")

        if "slots" in course_dict:
            target["slots"] = _sanitize_slots(course_dict["slots"])

        if "custom_dates" in course_dict:
            target["custom_dates"] = _sanitize_custom_dates(course_dict["custom_dates"])

        save_course_schedule(data, resolved)
        return data


def add_custom_session(
    course_id: str,
    date_str: str,
    start_time: str = "09:00",
    end_time: str = "10:30",
    label: str = "",
    file_path: Optional[Path] = None,
) -> dict:
    """Adds an explicit ad-hoc or makeup session date to a course."""
    if parse_any_date(date_str) is None:
        raise ValueError(f"Invalid session date: {date_str}")
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        target = next((c for c in data.get("courses", []) if c.get("id") == course_id), None)
        if target is None:
            raise ValueError(f"Course '{course_id}' not found.")
        customs = target.setdefault("custom_dates", [])
        customs.append({
            "date": str(date_str).strip(),
            "start_time": str(start_time or "09:00").strip(),
            "end_time": str(end_time or "10:30").strip(),
            "label": str(label or "").strip(),
        })
        save_course_schedule(data, resolved)
        return data


def delete_course(
    course_id: str,
    file_path: Optional[Path] = None
) -> dict:
    """Deletes a course from the schedule with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        courses = data.get("courses", [])

        orig_len = len(courses)
        courses = [c for c in courses if c.get("id") != course_id]
        if len(courses) == orig_len:
            raise ValueError(f"Course with ID '{course_id}' was not found.")

        data["courses"] = courses
        save_course_schedule(data, resolved)
        return data


def toggle_session_cancellation(
    course_id: str,
    date_jalali: str,
    is_cancelled: bool = True,
    reason: str = "Cancelled / Holiday",
    file_path: Optional[Path] = None,
    session_key: Optional[str] = None,
) -> dict:
    """Toggles session cancellation override with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        skey = _build_session_key(course_id, date_jalali, session_key)
        overrides = data.setdefault("session_overrides", {})
        if is_cancelled:
            overrides[skey] = {"status": "cancelled", "reason": reason}
        else:
            overrides.pop(skey, None)
        save_course_schedule(data, resolved)
        return data


def safe_recycle_audio_file(
    audio_filename: str,
    voice_dir: Path = Path("Voice"),
    output_dir: Path = Path("output"),
    trash_dir: Optional[Path] = None,
) -> bool:
    """
    Safely recycles an audio file if its transcript is verified.
    Uses OS Recycle Bin via send2trash first; falls back automatically to
    moving into DATA_DIR/.trash/ on headless Linux or containerized systems.
    """
    audio_path = voice_dir / audio_filename
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    stem = audio_path.stem
    raw_transcript = output_dir / stem / f"{stem}_raw.txt"

    if not raw_transcript.exists() or raw_transcript.stat().st_size < 100:
        raise ValueError(
            f"Cannot delete '{audio_filename}': Valid transcript deliverable is missing at {raw_transcript}."
        )

    if send2trash is not None:
        try:
            send2trash.send2trash(str(audio_path.resolve()))
            return True
        except Exception:
            pass

    # Headless fallback: move into local DATA_DIR/.trash/
    fallback_dir = Path(trash_dir) if trash_dir is not None else config_loader.TRASH_DIR
    fallback_dir.mkdir(parents=True, exist_ok=True)
    dest = fallback_dir / f"{int(time.time())}_{audio_path.name}"
    shutil.move(str(audio_path), str(dest))
    return True


if __name__ == "__main__":
    sched = load_course_schedule()
    print("Course schedule loaded successfully.")
    print("Courses defined:", [c["title"] for c in sched.get("courses", [])])
