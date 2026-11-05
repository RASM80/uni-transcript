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
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import send2trash

from bootstrap_lexicon import atomic_save_json
from jalali_utils import (
    format_jalali_date,
    get_current_jalali_date,
    get_jalali_day_of_week,
    get_persian_day_name,
    jalali_to_gregorian,
    parse_jalali_string,
    to_latin_digits,
    to_persian_digits,
)

SCHEDULE_FILE_PATH = Path("course_schedule.json")


def get_default_course_schedule() -> dict:
    """Returns the default semester schedule seed."""
    jy, jm, jd = get_current_jalali_date()
    # Current semester range (e.g. Mehr to Bahman)
    start_jy = jy
    return {
        "version": "1.0",
        "semester": {
            "name": f"نیم‌سال اول {start_jy}-{start_jy + 1}",
            "start_date": f"{start_jy}-07-01",
            "end_date": f"{start_jy}-10-30"
        },
        "courses": [
            {
                "id": "machines",
                "title": "نظریه جامع ماشین‌های الکتریکی",
                "instructor": "دکتر اسکندری",
                "color": "#3b82f6",
                "slots": [
                    {"day": 1, "start_time": "09:00", "end_time": "10:30"},
                    {"day": 3, "start_time": "09:00", "end_time": "10:30"}
                ]
            },
            {
                "id": "power",
                "title": "الکترونیک قدرت ۱",
                "instructor": "دکتر غفاری",
                "color": "#10b981",
                "slots": [
                    {"day": 1, "start_time": "10:30", "end_time": "12:00"},
                    {"day": 3, "start_time": "10:30", "end_time": "12:00"}
                ]
            },
            {
                "id": "fem",
                "title": "روش اجزای محدود (FEM)",
                "instructor": "دکتر حسینی",
                "color": "#8b5cf6",
                "slots": [
                    {"day": 0, "start_time": "13:30", "end_time": "15:00"},
                    {"day": 2, "start_time": "13:30", "end_time": "15:00"}
                ]
            }
        ],
        "session_overrides": {},
        "session_audio_links": {}
    }


def load_course_schedule(file_path: Path = SCHEDULE_FILE_PATH) -> dict:
    """Loads schedule from disk, seeding defaults if missing."""
    if not file_path.exists():
        data = get_default_course_schedule()
        atomic_save_json(data, file_path)
        return data

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        data = get_default_course_schedule()
        atomic_save_json(data, file_path)
        return data


def save_course_schedule(data: dict, file_path: Path = SCHEDULE_FILE_PATH) -> None:
    """Saves schedule safely to disk using atomic replacement."""
    atomic_save_json(data, file_path)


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
            "transcripts_ready": [],
            "can_delete_audio": False
        }

    if not linked_files:
        return {
            "state": "Missing Recording",
            "reason": "جلسه برگزار شده اما فایل صوتی ثبت نشده است",
            "audio_files": [],
            "transcripts_ready": [],
            "can_delete_audio": False
        }

    # Inspect linked audio parts and deliverables
    transcripts_ready = []
    pending_stems = []

    for audio_name in linked_files:
        stem = Path(audio_name).stem
        target_raw = output_root / stem / f"{stem}_raw.txt"
        target_srt = output_root / stem / f"{stem}.srt"
        if target_raw.exists() and target_raw.stat().st_size > 100:
            transcripts_ready.append({
                "audio_name": audio_name,
                "stem": stem,
                "raw_path": str(target_raw),
                "srt_path": str(target_srt) if target_srt.exists() else None
            })
        else:
            pending_stems.append(stem)

    all_done = (len(transcripts_ready) == len(linked_files)) and (len(linked_files) > 0)
    final_state = "Recorded & Transcribed" if all_done else "Pending Processing"

    return {
        "state": final_state,
        "audio_files": linked_files,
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
    file_path: Path = SCHEDULE_FILE_PATH
) -> dict:
    """Links one or more audio files to a course session."""
    data = load_course_schedule(file_path)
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
    save_course_schedule(data, file_path)
    return data


def unlink_audio_from_session(
    course_id: str,
    date_jalali: str,
    audio_filename: str,
    file_path: Path = SCHEDULE_FILE_PATH
) -> dict:
    """Unlinks a specific audio file from a course session."""
    data = load_course_schedule(file_path)
    session_key = f"{course_id}:{date_jalali}"
    links = data.setdefault("session_audio_links", {})
    if session_key in links:
        links[session_key] = [f for f in links[session_key] if f != audio_filename]
        if not links[session_key]:
            del links[session_key]
    save_course_schedule(data, file_path)
    return data


def get_audio_file_assignments(
    schedule_data: Optional[dict] = None,
    file_path: Path = SCHEDULE_FILE_PATH
) -> Dict[str, List[dict]]:
    """Returns mapping of audio filename -> list of assigned session metadata."""
    if schedule_data is None:
        schedule_data = load_course_schedule(file_path)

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
    file_path: Path = SCHEDULE_FILE_PATH
) -> dict:
    """
    Adds a new course with weekly timetable slots to the schedule.
    """
    data = load_course_schedule(file_path)
    courses = data.setdefault("courses", [])

    raw_title = str(course_dict.get("title", "")).strip()
    if not raw_title:
        raise ValueError("عنوان درس نمی‌تواند خالی باشد.")

    course_id = str(course_dict.get("id", "")).strip().lower()
    if not course_id:
        # Generate safe slug based on count and timestamp
        import re
        slug_seed = re.sub(r"[^\w\s-]", "", raw_title).strip().replace(" ", "_")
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
    save_course_schedule(data, file_path)
    return data


def update_course(
    course_id: str,
    course_dict: Dict[str, Any],
    file_path: Path = SCHEDULE_FILE_PATH
) -> dict:
    """
    Updates an existing course metadata and timetable slots.
    """
    data = load_course_schedule(file_path)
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

    save_course_schedule(data, file_path)
    return data


def delete_course(
    course_id: str,
    file_path: Path = SCHEDULE_FILE_PATH
) -> dict:
    """
    Deletes a course from the schedule.
    """
    data = load_course_schedule(file_path)
    courses = data.get("courses", [])

    orig_len = len(courses)
    courses = [c for c in courses if c.get("id") != course_id]
    if len(courses) == orig_len:
        raise ValueError(f"درس با شناسه '{course_id}' یافت نشد.")

    data["courses"] = courses
    save_course_schedule(data, file_path)
    return data


def toggle_session_cancellation(
    course_id: str,
    date_jalali: str,
    is_cancelled: bool = True,
    reason: str = "تعطیل رسمی یا لغو کلاس",
    file_path: Path = SCHEDULE_FILE_PATH
) -> dict:
    """Toggles session cancellation override."""
    data = load_course_schedule(file_path)
    session_key = f"{course_id}:{date_jalali}"
    overrides = data.setdefault("session_overrides", {})
    if is_cancelled:
        overrides[session_key] = {"status": "cancelled", "reason": reason}
    else:
        overrides.pop(session_key, None)
    save_course_schedule(data, file_path)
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
