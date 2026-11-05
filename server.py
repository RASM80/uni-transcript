#!/usr/bin/env python3
"""
server.py - FastAPI Control Center for Academic Lecture Transcription System

Exposes REST APIs, authentication, mobile chunked audio ingress, Jalali timetable
management, disconnected batch control, and static web dashboard files.
"""

import datetime
import hashlib
import json
import os
import secrets
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from bootstrap_lexicon import (
    MEMORY_FILE_PATH,
    atomic_save_json,
    normalize_persian_text,
)
from course_schedule import (
    add_course,
    delete_course,
    get_all_semester_sessions,
    get_audio_file_assignments,
    link_audio_to_session,
    load_course_schedule,
    safe_recycle_audio_file,
    save_course_schedule,
    toggle_session_cancellation,
    unlink_audio_from_session,
    update_course,
)
from geo_guard import (
    GeoCheckFailedException,
    IranianIPBlockedException,
    verify_outbound_ip,
)
from api_transcribe import (
    load_batch_registry,
    load_lexicon_memory,
    submit_batch_pipeline,
    sync_batch_status,
    update_lexicon_with_audits,
)

AUTH_FILE = Path(".web_auth.json")
VOICE_DIR = Path("Voice")
OUTPUT_DIR = Path("output")

VOICE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Uni-Transcript Academic Control Center")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==============================================================================
# AUTHENTICATION & BRUTE-FORCE RATE LIMITING
# ==============================================================================

_FAILED_ATTEMPTS: Dict[str, List[float]] = {}
_ACTIVE_SESSIONS: Dict[str, float] = {}  # token -> created_at


def get_or_create_pin() -> str:
    """Reads configured PIN from .web_auth.json or generates a 6-digit default."""
    if AUTH_FILE.exists():
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return str(data.get("pin", "123456"))
        except Exception:
            pass
    # Default initial PIN: 123456
    default_pin = "123456"
    atomic_save_json({"pin": default_pin, "created_at": datetime.datetime.now().isoformat()}, AUTH_FILE)
    return default_pin


def check_auth_token(request: Request) -> bool:
    """Validates session token from cookie, header, or query param."""
    token = request.cookies.get("uni_session")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    if not token:
        token = request.query_params.get("token")

    if token and token in _ACTIVE_SESSIONS:
        return True
    return False


def require_auth(request: Request):
    """FastAPI dependency requiring authentication."""
    if not check_auth_token(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please enter your PIN."
        )


# ==============================================================================
# API ENDPOINTS
# ==============================================================================

@app.post("/api/auth/login")
async def login(request: Request, payload: Dict[str, str], response: Response):
    """Authenticates user PIN with brute-force rate limiting."""
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()

    # Clean old failed attempts (> 10 minutes)
    attempts = _FAILED_ATTEMPTS.get(client_ip, [])
    attempts = [t for t in attempts if now - t < 600]
    _FAILED_ATTEMPTS[client_ip] = attempts

    if len(attempts) >= 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="تعداد تلاش‌های ناموفق بیش از حد مجاز است. لطفاً ۱۰ دقیقه بعد دوباره امتحان کنید."
        )

    entered_pin = str(payload.get("pin", "")).strip()
    actual_pin = get_or_create_pin()

    if entered_pin != actual_pin:
        _FAILED_ATTEMPTS[client_ip].append(now)
        remaining = 5 - len(_FAILED_ATTEMPTS[client_ip])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"رمز عبور (PIN) اشتباه است. {remaining} تلاش دیگر باقی مانده است."
        )

    # Success: issue session token
    _FAILED_ATTEMPTS[client_ip] = []
    session_token = secrets.token_hex(24)
    _ACTIVE_SESSIONS[session_token] = now

    response.set_cookie(
        key="uni_session",
        value=session_token,
        httponly=True,
        max_age=30 * 86400,
        samesite="lax"
    )

    return {"status": "authenticated", "token": session_token}


@app.get("/api/auth/verify")
async def verify_auth(request: Request):
    """Checks whether current client session is authenticated."""
    is_auth = check_auth_token(request)
    return {"authenticated": is_auth}


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    """Terminates active session and removes session cookie."""
    token = request.cookies.get("uni_session")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    if not token:
        token = request.query_params.get("token")
    if token and token in _ACTIVE_SESSIONS:
        del _ACTIVE_SESSIONS[token]
    response.delete_cookie(key="uni_session")
    return {"status": "logged_out"}


@app.get("/api/status")
async def get_system_status():
    """Returns network Geo-Guard status, VPN check, and batch jobs summary."""
    try:
        geo = verify_outbound_ip()
        geo_status = {
            "status": "ok",
            "country": geo.get("country", "Unknown"),
            "ip": geo.get("ip", "0.0.0.0"),
            "is_iran": False,
            "message": f"اتصال امن تأیید شد: کشور خروجی {geo.get('country')}"
        }
    except IranianIPBlockedException as e:
        geo_status = {
            "status": "blocked",
            "country": "IR",
            "ip": "Iran",
            "is_iran": True,
            "message": "🚫 آی‌پی ایران شناسایی شد! اتصال مستقیم به گوگل مسدود است. لطفاً فیلترشکن خود را روشن کنید."
        }
    except GeoCheckFailedException:
        geo_status = {
            "status": "warning",
            "country": "Unknown",
            "ip": "Unknown",
            "is_iran": False,
            "message": "⚠️ بررسی موقعیت آی‌پی ناموفق بود. وضعیت اینترنت را بررسی کنید."
        }

    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    pending_count = sum(1 for j in jobs.values() if "SUCCEEDED" not in str(j.get("state", "")))

    return {
        "geo": geo_status,
        "batch_jobs": {
            "total": len(jobs),
            "pending": pending_count,
            "jobs": jobs
        }
    }


@app.get("/api/schedule", dependencies=[Depends(require_auth)])
async def get_schedule(include_far_future: bool = False, max_future_days: int = 7):
    """
    Returns academic course timetable and session attendance.
    By default, excludes sessions beyond the future week (delta_days > max_future_days).
    """
    sched_data = load_course_schedule()
    sessions = get_all_semester_sessions(
        sched_data,
        output_root=OUTPUT_DIR,
        voice_root=VOICE_DIR,
        include_far_future=include_far_future,
        max_future_days=max_future_days
    )
    return {
        "semester": sched_data.get("semester", {}),
        "courses": sched_data.get("courses", []),
        "sessions": sessions
    }


# ==============================================================================
# COURSE MANAGEMENT APIs (ADD, EDIT, REMOVE & TIMING)
# ==============================================================================

@app.get("/api/courses", dependencies=[Depends(require_auth)])
async def get_courses_list():
    """Returns list of configured courses and timetable slots."""
    sched_data = load_course_schedule()
    return {
        "courses": sched_data.get("courses", []),
        "semester": sched_data.get("semester", {})
    }


@app.post("/api/courses", dependencies=[Depends(require_auth)])
async def create_course(payload: Dict[str, Any]):
    """Creates a new academic course with timetable slots."""
    try:
        updated = add_course(payload)
        return {"status": "created", "courses": updated.get("courses", [])}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/api/courses/{course_id}", dependencies=[Depends(require_auth)])
async def edit_course(course_id: str, payload: Dict[str, Any]):
    """Updates course metadata and timetable slots."""
    try:
        updated = update_course(course_id, payload)
        return {"status": "updated", "courses": updated.get("courses", [])}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/courses/{course_id}", dependencies=[Depends(require_auth)])
async def remove_course(course_id: str):
    """Deletes a course from the schedule."""
    try:
        updated = delete_course(course_id)
        return {"status": "deleted", "courses": updated.get("courses", [])}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/schedule/override", dependencies=[Depends(require_auth)])
async def override_session(payload: Dict[str, Any]):
    """Sets or clears class cancellation status for a session."""
    course_id = payload.get("course_id")
    date_jalali = payload.get("date_jalali")
    is_cancelled = bool(payload.get("is_cancelled", True))
    reason = payload.get("reason", "تعطیل رسمی یا لغو کلاس")

    if not course_id or not date_jalali:
        raise HTTPException(status_code=400, detail="Missing course_id or date_jalali")

    updated = toggle_session_cancellation(course_id, date_jalali, is_cancelled, reason)
    return {"status": "ok", "overrides": updated.get("session_overrides", {})}


@app.post("/api/sessions/link", dependencies=[Depends(require_auth)])
async def link_session_audio(payload: Dict[str, Any]):
    """Links one or more audio files to a specific course date slot."""
    course_id = payload.get("course_id")
    date_jalali = payload.get("date_jalali")
    audio_files = payload.get("audio_files", [])
    replace = bool(payload.get("replace", False))

    if not course_id or not date_jalali:
        raise HTTPException(status_code=400, detail="Missing course_id or date_jalali")

    updated = link_audio_to_session(course_id, date_jalali, audio_files, replace=replace)
    return {"status": "ok", "links": updated.get("session_audio_links", {})}


@app.post("/api/sessions/unlink", dependencies=[Depends(require_auth)])
async def unlink_session_audio(payload: Dict[str, Any]):
    """Unlinks a specific audio file from a course date slot."""
    course_id = payload.get("course_id")
    date_jalali = payload.get("date_jalali")
    audio_file = payload.get("audio_file")

    if not course_id or not date_jalali or not audio_file:
        raise HTTPException(status_code=400, detail="Missing course_id, date_jalali, or audio_file")

    updated = unlink_audio_from_session(course_id, date_jalali, audio_file)
    return {"status": "ok", "links": updated.get("session_audio_links", {})}


@app.get("/api/voice/files", dependencies=[Depends(require_auth)])
async def list_voice_files():
    """Lists all audio recordings in the Voice/ repository with course session assignments."""
    sched_data = load_course_schedule()
    assignments = get_audio_file_assignments(sched_data)

    files = []
    if VOICE_DIR.exists():
        for p in VOICE_DIR.iterdir():
            if p.is_file() and p.suffix.lower() in [".m4a", ".mp3", ".wav", ".ogg", ".aac"]:
                stat = p.stat()
                file_assignments = assignments.get(p.name, [])
                files.append({
                    "name": p.name,
                    "stem": p.stem,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                    "modified": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    "assigned_to": file_assignments
                })
    files.sort(key=lambda x: x["name"])
    return {"files": files}


@app.post("/api/upload", dependencies=[Depends(require_auth)])
async def upload_audio_chunk(
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    filename: str = Form(...),
    chunk_file: UploadFile = File(...)
):
    """
    Receives sliced audio uploads (5MB blocks) with automatic assembly upon completion.
    """
    safe_name = Path(filename).name
    staging_dir = VOICE_DIR / f".upload_{upload_id}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    part_path = staging_dir / f"slice_{chunk_index:05d}.part"
    with open(part_path, "wb") as f:
        content = await chunk_file.read()
        f.write(content)

    # Check if all chunks have arrived
    parts = list(staging_dir.glob("slice_*.part"))
    if len(parts) == total_chunks:
        # Assemble
        target_path = VOICE_DIR / safe_name
        parts.sort(key=lambda p: p.name)
        with open(target_path, "wb") as out_f:
            for p in parts:
                with open(p, "rb") as in_f:
                    shutil.copyfileobj(in_f, out_f)

        # Cleanup staging
        shutil.rmtree(staging_dir, ignore_errors=True)
        return {
            "status": "complete",
            "filename": safe_name,
            "size_mb": round(target_path.stat().st_size / (1024 * 1024), 2)
        }

    return {"status": "chunk_received", "chunk_index": chunk_index, "received_so_far": len(parts)}


@app.post("/api/batch/submit", dependencies=[Depends(require_auth)])
async def trigger_batch_job(payload: Dict[str, Any]):
    """Submits selected audio files to the Gemini Cloud Batch API."""
    audio_names = payload.get("audio_files", [])
    model_name = payload.get("model", "gemini-3.1-flash-lite")
    course_key = payload.get("course", "auto")

    # Enforce Geo-Guard
    try:
        verify_outbound_ip()
    except IranianIPBlockedException as e:
        raise HTTPException(status_code=403, detail=str(e))
    except GeoCheckFailedException as e:
        raise HTTPException(status_code=503, detail=str(e))

    audio_paths = []
    for name in audio_names:
        p = VOICE_DIR / Path(name).name
        if p.exists():
            audio_paths.append(p)

    if not audio_paths:
        raise HTTPException(status_code=400, detail="هیچ فایل معتبری برای ارسال انتخاب نشده است.")

    result = submit_batch_pipeline(
        audio_files=audio_paths,
        course_key=course_key,
        model_name=model_name,
        output_root=str(OUTPUT_DIR),
        detach=True
    )

    return {"status": "ok", "batch_result": result}


@app.post("/api/batch/sync", dependencies=[Depends(require_auth)])
async def sync_batch_jobs(payload: Optional[Dict[str, Any]] = None):
    """Queries Google Cloud for batch job completions and updates deliverables."""
    try:
        verify_outbound_ip()
    except Exception as e:
        raise HTTPException(status_code=403, detail=f"Geo-Guard Check Failed: {e}")

    job_id = payload.get("job_id") if payload else None
    res = sync_batch_status(specific_job_id=job_id, output_root=str(OUTPUT_DIR))
    return res


@app.get("/api/transcripts/{stem}", dependencies=[Depends(require_auth)])
async def get_transcript_details(stem: str):
    """Fetches verbatim raw transcript, subtitles, and log output for a lecture."""
    clean_stem = Path(stem).name
    lecture_dir = OUTPUT_DIR / clean_stem

    raw_file = lecture_dir / f"{clean_stem}_raw.txt"
    srt_file = lecture_dir / f"{clean_stem}.srt"
    log_file = lecture_dir / f"{clean_stem}_transcription.log"

    raw_text = raw_file.read_text(encoding="utf-8") if raw_file.exists() else ""
    srt_text = srt_file.read_text(encoding="utf-8") if srt_file.exists() else ""
    log_text = log_file.read_text(encoding="utf-8") if log_file.exists() else ""

    return {
        "stem": clean_stem,
        "has_transcript": bool(raw_text),
        "raw_text": raw_text,
        "srt_text": srt_text,
        "log_text": log_text
    }


@app.delete("/api/audio/{filename}", dependencies=[Depends(require_auth)])
async def delete_audio_file(filename: str):
    """Safely recycles audio file to Windows Recycle Bin if transcript exists."""
    clean_name = Path(filename).name
    try:
        safe_recycle_audio_file(clean_name, voice_dir=VOICE_DIR, output_dir=OUTPUT_DIR)
        return {"status": "recycled", "filename": clean_name}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/lexicon/{course}", dependencies=[Depends(require_auth)])
async def get_course_lexicon(course: str):
    """Fetches course technical vocabulary and active phonetic corrections."""
    memory_data = load_lexicon_memory(MEMORY_FILE_PATH)
    course_info = memory_data.get("courses", {}).get(course, {})
    return {
        "course": course,
        "base_lexicon": course_info.get("base_lexicon", []),
        "learned_corrections": course_info.get("learned_corrections", {}),
        "provisional_corrections": course_info.get("provisional_corrections", {})
    }


@app.post("/api/lexicon/{course}", dependencies=[Depends(require_auth)])
async def update_course_lexicon(course: str, payload: Dict[str, Any]):
    """Adds a new technical term or phonetic correction rule."""
    memory_data = load_lexicon_memory(MEMORY_FILE_PATH)
    course_info = memory_data.setdefault("courses", {}).setdefault(course, {
        "base_lexicon": [], "learned_corrections": {}, "provisional_corrections": {}
    })

    new_term = payload.get("new_term")
    if new_term:
        term_clean = str(new_term).strip()
        if term_clean not in course_info["base_lexicon"]:
            course_info["base_lexicon"].append(term_clean)

    correction = payload.get("correction")
    if correction and isinstance(correction, dict):
        misheard = normalize_persian_text(str(correction.get("misheard", "")).strip())
        corrected = normalize_persian_text(str(correction.get("corrected", "")).strip())
        if misheard and corrected:
            course_info["learned_corrections"][misheard] = {
                "corrected": corrected,
                "type": correction.get("type", "phonetic"),
                "count": 5,
                "status": "active",
                "last_seen": datetime.date.today().isoformat(),
                "lectures": ["manual_ui_entry"]
            }

    atomic_save_json(memory_data, MEMORY_FILE_PATH)
    return {"status": "ok", "course": course}


@app.post("/api/feedback/extract", dependencies=[Depends(require_auth)])
async def extract_feedback_from_notes(payload: Dict[str, Any]):
    """
    Lightweight candidate extractor: compares student's manual notes against
    raw verbatim transcript to identify technical terms or variables that were misheard.
    """
    stem = payload.get("stem", "")
    course_id = payload.get("course_id", "power")
    student_notes = payload.get("student_notes", "")

    raw_file = OUTPUT_DIR / stem / f"{stem}_raw.txt"
    raw_text = raw_file.read_text(encoding="utf-8") if raw_file.exists() else ""

    if not student_notes or not raw_text:
        return {"candidates": []}

    # Extract English tokens and specialized technical words from student notes
    import re
    note_tokens = set(re.findall(r"\b[A-Za-z0-9_]{2,15}\b", student_notes))
    raw_tokens = set(re.findall(r"\b[A-Za-z0-9_]{2,15}\b", raw_text))

    # Missing variables that student used in notes
    missing_vars = note_tokens - raw_tokens
    candidates = []

    for v in sorted(missing_vars)[:10]:
        candidates.append({
            "term": v,
            "type": "variable",
            "suggestion": f"اضافه کردن '{v}' به واژگان تخصصی درس"
        })

    return {"candidates": candidates}


# Mount Static Files (Dashboard UI)
STATIC_DIR = Path("static")
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def root():
    """Serves the main single-page application dashboard."""
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"message": "Uni-Transcript Web Dashboard is initializing."}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
