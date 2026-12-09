#!/usr/bin/env python3
"""
course_schedule.py - Academic Course Schedule, Timetable & Attendance Store

Manages course definitions, recurring weekly timetable slots (Saturday=0 .. Friday=6),
semester boundaries, session attendance state machine, and audio file linkages.
Uses Windows-safe atomic file replacement.
"""

import datetime
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import send2trash

from bootstrap_lexicon import atomic_save_json
from config_loader import COURSE_SCHEDULE_PATH, load_courses_config
from jalali_utils import (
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


def get_default_course_schedule() -> dict:
    """Returns the default semester schedule seed loaded from courses_config.json."""
    jy, jm, jd = get_current_jalali_date()
    start_jy = jy
    courses_cfg = load_courses_config()
    return {
        "version": "1.0",
        "semester": {
            "name": f"نیم‌سال اول {start_jy}-{start_jy + 1}",
            "start_date": f"{start_jy}-07-01",
            "end_date": f"{start_jy}-10-30"
        },
        "courses": list(courses_cfg.get("default_schedule_courses", [])),
        "session_overrides": {},
        "session_audio_links": {}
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
        return "هوش مصنوعی نامشخص"
    m = model_str.strip()
    m_lower = m.lower()
    if "gemini-3-flash" in m_lower or "gemini-3.0-flash" in m_lower:
        return "Gemini 3 Flash"
    if "gemini-3.8-flash" in m_lower:
        return "Gemini 3.8 Flash"
    if "gemini-2.5-flash" in m_lower:
        return "Gemini 2.5 Flash"
    if "gemini-2.5-pro" in m_lower:
        return "Gemini 2.5 Pro"
    if "gemini-1.5-flash" in m_lower:
        return "Gemini 1.5 Flash"
    if "gemini-1.5-pro" in m_lower:
        return "Gemini 1.5 Pro"
    if "gemini" in m_lower:
        clean = m.split("/")[-1].replace("-preview", "").replace("_", " ").title()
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
            "word_count": 0,
            "char_count": 0,
            "has_srt": False,
            "raw_size": 0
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

    # If completed_dt not found in log, use file modification timestamp
    if completed_dt is None:
        completed_dt = datetime.datetime.fromtimestamp(raw_stat.st_mtime)

    # If model_name not found in log, check frontmatter in raw_file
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

    # Count words if not in log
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

    # Format Jalali dates
    jy, jm, jd = gregorian_to_jalali(completed_dt.year, completed_dt.month, completed_dt.day)
    time_str = completed_dt.strftime("%H:%M")
    jalali_date_str = f"{jy:04d}/{jm:02d}/{jd:02d}"
    jalali_datetime_formatted = to_persian_digits(f"{jalali_date_str} {time_str}")
    jalali_date_formatted = to_persian_digits(jalali_date_str)

    return {
        "is_transcribed": True,
        "stem": clean_stem,
        "model": model_name,
        "model_display": format_model_display_name(model_name),
        "completed_at": completed_dt.isoformat(),
        "completed_at_jalali": jalali_datetime_formatted,
        "completed_at_jalali_date": jalali_date_formatted,
        "word_count": word_count,
        "char_count": raw_size,
        "has_srt": has_srt,
        "raw_size": raw_size
    }


def compute_session_state(
    session_key: str,
    jalali_date_str: str,
    schedule_data: dict,
    output_root: Path = Path("output"),
    voice_root: Path = Path("Voice")
) -> dict:
    """
    Evaluates the deterministic state of a course session slot.
    Returns: {
        "state": "Recorded & Transcribed" | "Pending Processing" | "Missing Recording" | "Cancelled / Off" | "Upcoming",
        "audio_files": [...],
        "audio_details": [...],
        "transcripts_ready": [...],
        "can_delete_audio": bool
    }
    """
    # 1. Check for user cancellation override
    overrides = schedule_data.get("session_overrides", {})
    if session_key in overrides and overrides[session_key].get("status") == "cancelled":
        return {
            "state": "Cancelled / Off",
            "reason": overrides[session_key].get("reason", "تعطیل رسمی یا لغو کلاس"),
            "audio_files": [],
            "audio_details": [],
            "transcripts_ready": [],
            "can_delete_audio": False
        }

    # 2. Check calendar chronology
    jy, jm, jd = parse_jalali_string(jalali_date_str)
    gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
    session_dt = datetime.date(gy, gm, gd)
    today = datetime.date.today()

    linked_files = schedule_data.get("session_audio_links", {}).get(session_key, [])

    if session_dt > today and not linked_files:
        return {
            "state": "Upcoming",
            "reason": "جلسه در آینده برگزار می‌شود",
            "audio_files": [],
            "audio_details": [],
            "transcripts_ready": [],
            "can_delete_audio": False
        }

    if not linked_files:
        return {
            "state": "Missing Recording",
            "reason": "جلسه برگزار شده اما فایل صوتی ثبت نشده است",
            "audio_files": [],
            "audio_details": [],
            "transcripts_ready": [],
            "can_delete_audio": False
        }

    # Inspect linked audio parts and deliverables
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
            "word_count": meta.get("word_count", 0) if is_ready else 0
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
                "word_count": meta.get("word_count", 0)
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
        "can_delete_audio": all_done
    }


def get_all_semester_sessions(
    schedule_data: Optional[dict] = None,
    output_root: Path = Path("output"),
    voice_root: Path = Path("Voice"),
    include_far_future: bool = False,
    max_future_days: int = 7
) -> List[dict]:
    """
    Computes scheduled session instances across the semester dates.
    By default, excludes sessions beyond the upcoming week (delta_days > max_future_days),
    fulfilling the requirement that sessions whose time has not come are not shown,
    with only the future week displayed.
    """
    if schedule_data is None:
        schedule_data = load_course_schedule()

    semester = schedule_data.get("semester", {})
    start_jy, start_jm, start_jd = parse_jalali_string(semester.get("start_date", "1405-07-01"))
    end_jy, end_jm, end_jd = parse_jalali_string(semester.get("end_date", "1405-10-30"))

    start_gy, start_gm, start_gd = jalali_to_gregorian(start_jy, start_jm, start_jd)
    end_gy, end_gm, end_gd = jalali_to_gregorian(end_jy, end_jm, end_jd)

    start_date = datetime.date(start_gy, start_gm, start_gd)
    end_date = datetime.date(end_gy, end_gm, end_gd)
    today = datetime.date.today()

    courses = schedule_data.get("courses", [])
    sessions = []

    current = start_date
    delta_day = datetime.timedelta(days=1)

    while current <= end_date:
        delta_days = (current - today).days
        is_past = delta_days < 0
        is_today = delta_days == 0
        is_future_week = (0 <= delta_days <= max_future_days)
        is_far_future = delta_days > max_future_days

        # Exclude far-future sessions if include_far_future is False
        if not include_far_future and is_far_future:
            current += delta_day
            continue

        cur_jy, cur_jm, cur_jd = format_jalali_tuple(current)
        day_of_week = get_jalali_day_of_week(cur_jy, cur_jm, cur_jd)
        jalali_str = f"{cur_jy:04d}-{cur_jm:02d}-{cur_jd:02d}"

        # Compute academic week boundaries (Saturday to Friday)
        week_sat_date = current - datetime.timedelta(days=day_of_week)
        week_fri_date = week_sat_date + datetime.timedelta(days=6)
        sat_jy, sat_jm, sat_jd = format_jalali_tuple(week_sat_date)
        fri_jy, fri_jm, fri_jd = format_jalali_tuple(week_fri_date)
        week_key = f"{sat_jy:04d}-{sat_jm:02d}-{sat_jd:02d}"
        week_num = max(1, (week_sat_date - start_date).days // 7 + 1)
        is_current_week = (week_sat_date <= today <= week_fri_date)
        is_next_week = (week_sat_date <= (today + datetime.timedelta(days=7)) <= week_fri_date and not is_current_week)

        from jalali_utils import PERSIAN_MONTH_NAMES
        if sat_jm == fri_jm:
            week_label = f"هفته {week_num}: {sat_jd} الی {fri_jd} {PERSIAN_MONTH_NAMES[sat_jm - 1]} {sat_jy}"
        else:
            week_label = f"هفته {week_num}: {sat_jd} {PERSIAN_MONTH_NAMES[sat_jm - 1]} الی {fri_jd} {PERSIAN_MONTH_NAMES[fri_jm - 1]} {sat_jy}"

        for c in courses:
            for slot in c.get("slots", []):
                if slot.get("day") == day_of_week:
                    session_key = f"{c['id']}:{jalali_str}"
                    state_info = compute_session_state(
                        session_key=session_key,
                        jalali_date_str=jalali_str,
                        schedule_data=schedule_data,
                        output_root=output_root,
                        voice_root=voice_root
                    )
                    sessions.append({
                        "session_key": session_key,
                        "course_id": c["id"],
                        "course_title": c["title"],
                        "course_color": c.get("color", "#3b82f6"),
                        "instructor": c.get("instructor", ""),
                        "jalali_date": jalali_str,
                        "jalali_formatted": format_jalali_date(cur_jy, cur_jm, cur_jd, localized_digits=True),
                        "day_name": get_persian_day_name(day_of_week),
                        "start_time": slot["start_time"],
                        "end_time": slot["end_time"],
                        "is_past": is_past,
                        "is_today": is_today,
                        "is_future_week": is_future_week,
                        "is_far_future": is_far_future,
                        "days_diff": delta_days,
                        "week_key": week_key,
                        "week_number": week_num,
                        "week_label": week_label,
                        "week_start_jalali": f"{sat_jy:04d}-{sat_jm:02d}-{sat_jd:02d}",
                        "week_end_jalali": f"{fri_jy:04d}-{fri_jm:02d}-{fri_jd:02d}",
                        "is_current_week": is_current_week,
                        "is_next_week": is_next_week,
                        **state_info
                    })
        current += delta_day

    return sessions


def format_jalali_tuple(gregorian_dt: datetime.date) -> Tuple[int, int, int]:
    """Helper to convert date to jalali tuple."""
    from jalali_utils import gregorian_to_jalali
    return gregorian_to_jalali(gregorian_dt.year, gregorian_dt.month, gregorian_dt.day)


def link_audio_to_session(
    course_id: str,
    date_jalali: str,
    audio_filenames: List[str],
    replace: bool = False,
    file_path: Optional[Path] = None
) -> dict:
    """Links one or more audio files to a course session with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        session_key = f"{course_id}:{date_jalali}"
        links = data.setdefault("session_audio_links", {})
        if replace:
            links[session_key] = [f for f in audio_filenames if f]
        else:
            existing = links.get(session_key, [])
            for f in audio_filenames:
                if f and f not in existing:
                    existing.append(f)
            links[session_key] = existing
        save_course_schedule(data, resolved)
        return data


def unlink_audio_from_session(
    course_id: str,
    date_jalali: str,
    audio_filename: str,
    file_path: Optional[Path] = None
) -> dict:
    """Unlinks a specific audio file from a course session with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        session_key = f"{course_id}:{date_jalali}"
        links = data.setdefault("session_audio_links", {})
        if session_key in links:
            links[session_key] = [f for f in links[session_key] if f != audio_filename]
            if not links[session_key]:
                del links[session_key]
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
        parts = session_key.split(":")
        c_id = parts[0] if len(parts) > 0 else ""
        d_jalali = parts[1] if len(parts) > 1 else ""
        c_title = courses_map.get(c_id, c_id)

        for f in files:
            assignments.setdefault(f, []).append({
                "session_key": session_key,
                "course_id": c_id,
                "course_title": c_title,
                "date_jalali": d_jalali
            })

    return assignments


def add_course(
    course_dict: Dict[str, Any],
    file_path: Optional[Path] = None
) -> dict:
    """
    Adds a new course with weekly timetable slots to the schedule with thread safety.
    """
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        courses = data.setdefault("courses", [])

        raw_title = str(course_dict.get("title", "")).strip()
        if not raw_title:
            raise ValueError("عنوان درس نمی‌تواند خالی باشد.")

        course_id = str(course_dict.get("id", "")).strip().lower()
        if not course_id:
            # Generate safe slug based on count and timestamp
            slug_seed = re.sub(r"[^\w\s-]", "", raw_title).strip().replace(" ", "_").lower()
            course_id = f"{slug_seed}_{int(datetime.datetime.now().timestamp())}" if slug_seed else f"course_{int(datetime.datetime.now().timestamp())}"

        if any(c.get("id") == course_id for c in courses):
            raise ValueError(f"درس با شناسه '{course_id}' قبلاً ثبت شده است.")

        instructor = str(course_dict.get("instructor", "")).strip()
        color = str(course_dict.get("color", "#3b82f6")).strip() or "#3b82f6"

        raw_slots = course_dict.get("slots", [])
        valid_slots = []
        for s in raw_slots:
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
                    "end_time": end_time
                })

        new_course = {
            "id": course_id,
            "title": raw_title,
            "instructor": instructor,
            "color": color,
            "slots": valid_slots
        }

        courses.append(new_course)
        save_course_schedule(data, resolved)
        return data


def update_course(
    course_id: str,
    course_dict: Dict[str, Any],
    file_path: Optional[Path] = None
) -> dict:
    """
    Updates an existing course metadata and timetable slots with thread safety.
    """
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
            raise ValueError(f"درس با شناسه '{course_id}' یافت نشد.")

        if "title" in course_dict:
            raw_title = str(course_dict["title"]).strip()
            if not raw_title:
                raise ValueError("عنوان درس نمی‌تواند خالی باشد.")
            target["title"] = raw_title

        if "instructor" in course_dict:
            target["instructor"] = str(course_dict["instructor"]).strip()

        if "color" in course_dict:
            col = str(course_dict["color"]).strip()
            if col:
                target["color"] = col

        if "slots" in course_dict:
            raw_slots = course_dict["slots"]
            valid_slots = []
            for s in raw_slots:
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
                        "end_time": end_time
                    })
            target["slots"] = valid_slots

        save_course_schedule(data, resolved)
        return data


def delete_course(
    course_id: str,
    file_path: Optional[Path] = None
) -> dict:
    """
    Deletes a course from the schedule with thread safety.
    """
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        courses = data.get("courses", [])

        orig_len = len(courses)
        courses = [c for c in courses if c.get("id") != course_id]
        if len(courses) == orig_len:
            raise ValueError(f"درس با شناسه '{course_id}' یافت نشد.")

        data["courses"] = courses
        save_course_schedule(data, resolved)
        return data


def toggle_session_cancellation(
    course_id: str,
    date_jalali: str,
    is_cancelled: bool = True,
    reason: str = "تعطیل رسمی یا لغو کلاس",
    file_path: Optional[Path] = None
) -> dict:
    """Toggles session cancellation override with thread safety."""
    resolved = file_path if file_path is not None else SCHEDULE_FILE_PATH
    with _SCHEDULE_MUTEX:
        data = load_course_schedule(resolved)
        session_key = f"{course_id}:{date_jalali}"
        overrides = data.setdefault("session_overrides", {})
        if is_cancelled:
            overrides[session_key] = {"status": "cancelled", "reason": reason}
        else:
            overrides.pop(session_key, None)
        save_course_schedule(data, resolved)
        return data


def safe_recycle_audio_file(
    audio_filename: str,
    voice_dir: Path = Path("Voice"),
    output_dir: Path = Path("output")
) -> bool:
    """
    Safely moves audio file to Windows Recycle Bin if transcript is verified.
    Raises ValueError if transcription output is missing or incomplete.
    """
    audio_path = voice_dir / audio_filename
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    stem = audio_path.stem
    raw_transcript = output_dir / stem / f"{stem}_raw.txt"

    # Strictly require verified transcript before allowing deletion
    if not raw_transcript.exists() or raw_transcript.stat().st_size < 100:
        raise ValueError(
            f"Cannot delete '{audio_filename}': Valid transcript deliverable is missing at {raw_transcript}."
        )

    # Soft deletion via Windows Recycle Bin
    send2trash.send2trash(str(audio_path.resolve()))
    return True


if __name__ == "__main__":
    sched = load_course_schedule()
    print("Course schedule loaded successfully.")
    print("Courses defined:", [c["title"] for c in sched.get("courses", [])])
