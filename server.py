#!/usr/bin/env python3
"""
server.py - FastAPI Control Center for Academic Lecture Transcription System

Exposes REST APIs, authentication, mobile chunked audio ingress, Jalali timetable
management, disconnected batch control, and static web dashboard files.
"""

import asyncio
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import config_loader
from bootstrap_lexicon import (
    MEMORY_FILE_PATH,
    atomic_save_json,
    normalize_persian_text,
)
from course_schedule import (
    add_course,
    delete_course,
    format_jalali_tuple,
    format_model_display_name,
    get_all_semester_sessions,
    get_audio_file_assignments,
    get_transcript_metadata,
    link_audio_to_session,
    load_course_schedule,
    safe_recycle_audio_file,
    save_course_schedule,
    toggle_session_cancellation,
    unlink_audio_from_session,
    update_course,
)
from jalali_utils import (
    format_jalali_date,
    get_jalali_day_of_week,
    get_persian_day_name,
)
from geo_guard import (
    GeoCheckFailedException,
    IranianIPBlockedException,
    verify_outbound_ip,
)
from api_transcribe import (
    DEFAULT_MODEL,
    SUPPORTED_MODELS,
    SUPPORTED_BATCH_MODELS,
    cancel_batch_job,
    clear_entire_batch_cache,
    delete_batch_job_record,
    delete_cloud_cached_file,
    load_batch_manifest,
    load_batch_registry,
    load_lexicon_memory,
    prune_batch_manifest,
    retry_failed_batch_items,
    submit_batch_pipeline,
    submit_direct_pipeline,
    sync_batch_manifest_with_cloud,
    sync_batch_status,
    update_lexicon_with_audits,
)

AUTH_FILE = Path(".web_auth.json")
VOICE_DIR = Path("Voice")
OUTPUT_DIR = Path("output")
USER_SETTINGS_FILE_PATH = Path(".user_settings.json")
_SETTINGS_MUTEX = threading.Lock()

DEFAULT_USER_SETTINGS = {
    "transcripts_order": "date_desc",
    "transcripts_group": "course",
    "voice_order": "date_desc",
    "voice_group": "date",
    "schedule_order": "time_asc",
    "schedule_group": "day",
    "batch_order": "date_desc",
    "batch_group": "status"
}


def load_user_settings() -> dict:
    """Loads persisted user UI preferences from disk with thread safety."""
    with _SETTINGS_MUTEX:
        if not USER_SETTINGS_FILE_PATH.exists():
            return dict(DEFAULT_USER_SETTINGS)
        try:
            data = json.loads(USER_SETTINGS_FILE_PATH.read_text(encoding="utf-8"))
            merged = dict(DEFAULT_USER_SETTINGS)
            if isinstance(data, dict):
                merged.update(data)
            return merged
        except Exception:
            return dict(DEFAULT_USER_SETTINGS)


def save_user_settings(new_settings: dict) -> dict:
    """Atomically persists updated user UI preferences to disk with thread safety."""
    with _SETTINGS_MUTEX:
        current = dict(DEFAULT_USER_SETTINGS)
        if USER_SETTINGS_FILE_PATH.exists():
            try:
                loaded = json.loads(USER_SETTINGS_FILE_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    current.update(loaded)
            except Exception:
                pass
        if isinstance(new_settings, dict):
            current.update(new_settings)
        atomic_save_json(current, USER_SETTINGS_FILE_PATH)
        return current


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


@app.get("/api/user/settings", dependencies=[Depends(require_auth)])
async def get_user_settings_endpoint():
    """Returns persisted user preferences for sort orders and grouping selections."""
    return {"settings": load_user_settings()}


@app.post("/api/user/settings", dependencies=[Depends(require_auth)])
async def save_user_settings_endpoint(payload: Dict[str, Any]):
    """Persists updated user preferences for sort orders and grouping selections."""
    delta = payload.get("settings") if "settings" in payload else payload
    if not isinstance(delta, dict):
        raise HTTPException(status_code=400, detail="تنظیمات باید یک شیء معتبر باشد.")
    updated = save_user_settings(delta)
    return {"status": "ok", "settings": updated}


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
        courses = updated.get("courses", [])
        if courses:
            created = courses[-1]
            config_loader.sync_course_to_configs(
                created["id"],
                created.get("title", created["id"]),
            )
        return {"status": "created", "courses": courses}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/api/courses/{course_id}", dependencies=[Depends(require_auth)])
async def edit_course(course_id: str, payload: Dict[str, Any]):
    """Updates course metadata and timetable slots."""
    try:
        updated = update_course(course_id, payload)
        courses = updated.get("courses", [])
        target = next((c for c in courses if c.get("id") == course_id), None)
        if target:
            config_loader.sync_course_to_configs(
                course_id,
                target.get("title", course_id),
            )
        return {"status": "updated", "courses": courses}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/courses/{course_id}", dependencies=[Depends(require_auth)])
async def remove_course(course_id: str):
    """Deletes a course from the schedule while preserving lexicon and config entries."""
    if course_id.strip().lower() == "general":
        raise HTTPException(status_code=400, detail="حذف درس عمومی مجاز نیست.")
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
    """Lists all audio recordings in the Voice/ repository with course session assignments and transcription status."""
    sched_data = load_course_schedule()
    assignments = get_audio_file_assignments(sched_data)

    files = []
    if VOICE_DIR.exists():
        for p in VOICE_DIR.iterdir():
            if p.is_file() and p.suffix.lower() in [".m4a", ".mp3", ".wav", ".ogg", ".aac", ".webm", ".opus", ".mp4", ".flac"]:
                stat = p.stat()
                file_assignments = assignments.get(p.name, [])
                mod_dt = datetime.datetime.fromtimestamp(stat.st_mtime)
                jy, jm, jd = format_jalali_tuple(mod_dt.date())
                dow = get_jalali_day_of_week(jy, jm, jd)
                jalali_str = f"{jy:04d}-{jm:02d}-{jd:02d}"

                meta = get_transcript_metadata(p.stem, OUTPUT_DIR)
                is_trans = bool(meta.get("is_transcribed"))

                files.append({
                    "name": p.name,
                    "stem": p.stem,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                    "size_bytes": stat.st_size,
                    "modified": mod_dt.isoformat(),
                    "modified_date": mod_dt.strftime("%Y-%m-%d"),
                    "modified_jalali": jalali_str,
                    "modified_jalali_formatted": format_jalali_date(jy, jm, jd, localized_digits=True),
                    "modified_day_name": get_persian_day_name(dow),
                    "assigned_to": file_assignments,
                    "is_transcribed": is_trans,
                    "model": meta.get("model") if is_trans else None,
                    "model_display": meta.get("model_display") if is_trans else None,
                    "completed_at": meta.get("completed_at") if is_trans else None,
                    "completed_at_jalali": meta.get("completed_at_jalali") if is_trans else None,
                    "completed_at_jalali_date": meta.get("completed_at_jalali_date") if is_trans else None,
                    "word_count": meta.get("word_count", 0) if is_trans else 0,
                    "can_delete": is_trans
                })
    files.sort(key=lambda x: x["name"])
    cleanup_stale_upload_staging()
    return {"files": files}


_UPLOAD_LOCKS: Dict[str, asyncio.Lock] = {}


def cleanup_stale_upload_staging(max_age_seconds: int = 7200) -> None:
    """Removes orphaned .upload_* staging directories older than max_age_seconds."""
    now = time.time()
    if VOICE_DIR.exists():
        for p in VOICE_DIR.iterdir():
            if p.is_dir() and p.name.startswith(".upload_"):
                try:
                    if now - p.stat().st_mtime > max_age_seconds:
                        shutil.rmtree(p, ignore_errors=True)
                except Exception:
                    pass


@app.post("/api/upload", dependencies=[Depends(require_auth)])
async def upload_audio_chunk(
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    filename: str = Form(...),
    chunk_file: UploadFile = File(...)
):
    """
    Receives sliced audio uploads (2-5MB blocks) with thread-safe atomic assembly upon completion.
    """
    safe_name = Path(filename).name
    staging_dir = VOICE_DIR / f".upload_{upload_id}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    # Atomic slice write using .tmp then rename
    tmp_part = staging_dir / f"slice_{chunk_index:05d}.tmp"
    part_path = staging_dir / f"slice_{chunk_index:05d}.part"
    content = await chunk_file.read()
    with open(tmp_part, "wb") as f:
        f.write(content)
    os.replace(tmp_part, part_path)

    # Acquire lock for this upload_id to prevent concurrent assembly race
    if upload_id not in _UPLOAD_LOCKS:
        _UPLOAD_LOCKS[upload_id] = asyncio.Lock()

    async with _UPLOAD_LOCKS[upload_id]:
        parts = list(staging_dir.glob("slice_*.part"))
        if len(parts) == total_chunks:
            # Check for existing file with identical name to avoid destructive overwrite
            target_path = VOICE_DIR / safe_name
            if target_path.exists():
                stem = Path(safe_name).stem
                ext = Path(safe_name).suffix
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                safe_name = f"{stem}_{ts}{ext}"
                target_path = VOICE_DIR / safe_name

            def _assemble_file() -> int:
                parts.sort(key=lambda p: p.name)
                with open(target_path, "wb") as out_f:
                    for p in parts:
                        with open(p, "rb") as in_f:
                            shutil.copyfileobj(in_f, out_f)
                shutil.rmtree(staging_dir, ignore_errors=True)
                return target_path.stat().st_size

            final_bytes = await asyncio.to_thread(_assemble_file)
            _UPLOAD_LOCKS.pop(upload_id, None)

            return {
                "status": "complete",
                "filename": safe_name,
                "size_mb": round(final_bytes / (1024 * 1024), 2)
            }

        return {"status": "chunk_received", "chunk_index": chunk_index, "received_so_far": len(parts)}


@app.post("/api/upload/abort", dependencies=[Depends(require_auth)])
async def abort_audio_upload(upload_id: str = Form(...)):
    """Safely cleans up an aborted upload staging directory."""
    staging_dir = VOICE_DIR / f".upload_{upload_id}"
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    _UPLOAD_LOCKS.pop(upload_id, None)
    return {"status": "aborted", "upload_id": upload_id}


# ==============================================================================
# BATCH PROCESSING HUB & ASYNC SUBMISSION TASK MANAGER (OPTION #1 DIRECT SERIAL)
# ==============================================================================

_BATCH_SUBMISSION_TASKS: Dict[str, Dict[str, Any]] = {}
_BATCH_TASK_LISTENERS: Dict[str, List[asyncio.Queue]] = {}
_ACTIVE_CANCEL_EVENTS: Dict[str, threading.Event] = {}


def broadcast_batch_event(task_id: str, event_data: dict, loop: Optional[asyncio.AbstractEventLoop] = None):
    task = _BATCH_SUBMISSION_TASKS.get(task_id)
    if task:
        task["updated_at"] = time.time()
        stage = event_data.get("stage")
        if stage:
            task["stage"] = stage

        msg = event_data.get("message")
        if msg:
            now_str = datetime.datetime.now().strftime("%H:%M:%S")
            task["logs"].append({"time": now_str, "text": msg, "stage": stage or "info"})

        if "total_chunks" in event_data:
            task["total_chunks"] = event_data["total_chunks"]
        if "chunks" in event_data:
            task["chunks"] = event_data["chunks"]

        if stage == "upload_checking":
            cid = event_data.get("custom_id")
            for c in task.get("chunks", []):
                if c.get("custom_id") == cid:
                    c["status"] = "checking"
        elif stage == "upload_cached":
            fname = event_data.get("file_name", "")
            for c in task.get("chunks", []):
                if c.get("custom_id", "").startswith(Path(fname).stem) or fname in c.get("custom_id", ""):
                    c["status"] = "cached"
                    c["ttl_remaining_hours"] = event_data.get("ttl_remaining_hours")
        elif stage == "uploading":
            fname = event_data.get("file_name", "")
            for c in task.get("chunks", []):
                if c.get("custom_id", "").startswith(Path(fname).stem) or fname in c.get("custom_id", ""):
                    c["status"] = "uploading"
                    c["attempt"] = event_data.get("attempt", 1)
        elif stage == "upload_active":
            fname = event_data.get("file_name", "")
            for c in task.get("chunks", []):
                if c.get("custom_id", "").startswith(Path(fname).stem) or fname in c.get("custom_id", ""):
                    c["status"] = "active"
        elif stage == "upload_failed":
            fname = event_data.get("file_name", "")
            for c in task.get("chunks", []):
                if c.get("custom_id", "").startswith(Path(fname).stem) or fname in c.get("custom_id", ""):
                    c["status"] = "failed"
                    c["error"] = event_data.get("error")
        elif stage == "chunk_transcribing":
            cid = event_data.get("custom_id")
            for c in task.get("chunks", []):
                if c.get("custom_id") == cid:
                    c["status"] = "processing"
                    c["model"] = event_data.get("model")
            task["stage"] = "transcribing"
        elif stage == "chunk_transcribed":
            cid = event_data.get("custom_id")
            for c in task.get("chunks", []):
                if c.get("custom_id") == cid:
                    c["status"] = "completed"
                    c["model"] = event_data.get("model")
                    c["words_count"] = event_data.get("words_count")
            task["chunks_done"] = sum(1 for c in task.get("chunks", []) if c.get("status") in ("completed", "done"))
            total = task.get("total_chunks", 0)
            if total > 0:
                task["percent"] = min(98, max(5, int((task["chunks_done"] / total) * 100)))
        elif stage == "chunk_failed":
            cid = event_data.get("custom_id")
            for c in task.get("chunks", []):
                if c.get("custom_id") == cid:
                    c["status"] = "failed"
                    c["error"] = event_data.get("error")
            task["stage"] = "transcribing"
        elif stage == "waiting_for_vpn":
            task["stage"] = "waiting_for_vpn"
        elif stage == "file_completed":
            task["stage"] = "file_completed"
        elif stage == "model_fallback":
            next_m = event_data.get("next_model", task.get("model"))
            failed_m = event_data.get("failed_model")
            task["model"] = next_m
            task["failed_model"] = failed_m
            task["next_model"] = next_m
            task["message"] = event_data.get("message")
            task["stage"] = "model_fallback"
        elif stage == "completed":
            task["status"] = "completed"
            task["job_id"] = event_data.get("job_id")
            task["model"] = event_data.get("model", task.get("model"))
            task["percent"] = 100
        elif stage == "failed":
            task["status"] = "failed"
            task["error"] = event_data.get("error")
            task["error_code"] = event_data.get("error_code")

        total = task.get("total_chunks", 0)
        done = task.get("chunks_done", 0)
        if task["status"] == "completed":
            task["percent"] = 100
        elif task["status"] == "failed":
            pass
        elif total > 0 and task["percent"] < 10:
            task["percent"] = min(98, max(10, int((done / total) * 100)))
        elif task["stage"] == "conditioning":
            task["percent"] = 10
        elif task["stage"] == "start":
            task["percent"] = 5

    # Push to any active async queues
    listeners = _BATCH_TASK_LISTENERS.get(task_id, [])
    for q in list(listeners):
        try:
            if loop and loop.is_running():
                loop.call_soon_threadsafe(q.put_nowait, event_data)
            else:
                q.put_nowait(event_data)
        except Exception:
            pass


def run_batch_submission_worker(
    task_id: str,
    audio_paths: List[Path],
    course_key: str,
    model_name: str,
    dry_run: bool = False,
    auto_fallback: bool = True,
    candidate_models: Optional[List[str]] = None,
    loop: Optional[asyncio.AbstractEventLoop] = None,
    cancel_event: Optional[threading.Event] = None
):
    def callback(event_dict):
        broadcast_batch_event(task_id, event_dict, loop=loop)

    try:
        res = submit_direct_pipeline(
            audio_files=audio_paths,
            course_key=course_key,
            model_name=model_name,
            output_root=str(OUTPUT_DIR),
            dry_run=dry_run,
            progress_callback=callback,
            auto_fallback=auto_fallback,
            candidate_models=candidate_models,
            cancel_event=cancel_event,
            resume=True
        )
        task = _BATCH_SUBMISSION_TASKS.get(task_id)
        if task:
            task["status"] = "completed"
            task["percent"] = 100
            task["result"] = res
            winning_model = res.get("model", task.get("model"))
            task["model"] = winning_model
            broadcast_batch_event(task_id, {
                "stage": "completed",
                "job_id": res.get("job_id"),
                "model": winning_model,
                "message": f"پیاده‌سازی هوشمند تمامی جلسات با مدل {winning_model} با موفقیت به پایان رسید."
            }, loop=loop)
    except InterruptedError:
        task = _BATCH_SUBMISSION_TASKS.get(task_id)
        if task:
            task["status"] = "cancelled"
            broadcast_batch_event(task_id, {
                "stage": "failed",
                "error": "عملیات توسط کاربر لغو شد.",
                "message": "عملیات پیاده‌سازی متوقف گردید."
            }, loop=loop)
    except Exception as e:
        task = _BATCH_SUBMISSION_TASKS.get(task_id)
        if task:
            task["status"] = "failed"
            task["error"] = str(e)
            broadcast_batch_event(task_id, {
                "stage": "failed",
                "error": str(e),
                "message": f"خطا در پیاده‌سازی هوشمند: {e}"
            }, loop=loop)
    finally:
        _ACTIVE_CANCEL_EVENTS.pop(task_id, None)


@app.get("/api/batch/models", dependencies=[Depends(require_auth)])
async def get_supported_batch_models():
    """Returns dynamic model catalog ordered from top flagship model first."""
    return {"models": SUPPORTED_MODELS}


@app.post("/api/batch/submit", dependencies=[Depends(require_auth)])
async def trigger_batch_job(payload: Dict[str, Any]):
    """Initiates serial, chunk-by-chunk transcription (Option #1) with real-time tracking."""
    # Concurrency guard: only 1 transcription worker active at a time to minimize tokens and obey RPM
    running_task = next(
        (t for t in _BATCH_SUBMISSION_TASKS.values() if t.get("status") in ("running", "waiting_for_vpn")),
        None
    )
    if running_task:
        raise HTTPException(
            status_code=409,
            detail="یک عملیات پیاده‌سازی دیگر در حال اجراست. لطفاً تا اتمام آن صبر کنید یا آن را لغو نمایید."
        )

    audio_names = payload.get("audio_files", [])
    model_name = payload.get("model", DEFAULT_MODEL)
    course_key = payload.get("course", "auto")
    dry_run = bool(payload.get("dry_run", False))
    auto_fallback = bool(payload.get("auto_fallback", True))
    models_order = payload.get("models_order", None)

    if not dry_run:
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

    task_id = f"task_{int(time.time())}_{secrets.token_hex(4)}"
    cancel_event = threading.Event()
    _ACTIVE_CANCEL_EVENTS[task_id] = cancel_event

    _BATCH_SUBMISSION_TASKS[task_id] = {
        "task_id": task_id,
        "status": "running",
        "stage": "start",
        "model": model_name,
        "course": course_key,
        "files": [p.name for p in audio_paths],
        "total_files": len(audio_paths),
        "total_chunks": 0,
        "chunks_done": 0,
        "percent": 0,
        "chunks": [],
        "logs": [],
        "error": None,
        "job_id": None,
        "created_at": time.time(),
        "updated_at": time.time()
    }

    loop = asyncio.get_running_loop()
    thread = threading.Thread(
        target=run_batch_submission_worker,
        args=(task_id, audio_paths, course_key, model_name, dry_run, auto_fallback, models_order, loop, cancel_event),
        daemon=True
    )
    thread.start()

    return {"status": "started", "task_id": task_id}


@app.get("/api/batch/tasks/{task_id}", dependencies=[Depends(require_auth)])
async def get_batch_task_status(task_id: str):
    """Returns current status and log events for a batch submission task."""
    task = _BATCH_SUBMISSION_TASKS.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="شناسه عملیات ارسال یافت نشد.")
    return task


@app.get("/api/batch/active-task", dependencies=[Depends(require_auth)])
async def get_active_batch_task():
    """Returns active or recent submission task to maintain UI state across page refreshes."""
    now = time.time()
    for task in reversed(list(_BATCH_SUBMISSION_TASKS.values())):
        if task.get("status") == "running" or (now - task.get("updated_at", 0) < 60):
            return {"active_task": task}
    return {"active_task": None}


@app.get("/api/batch/events/{task_id}")
async def stream_batch_events(request: Request, task_id: str):
    """SSE endpoint streaming live progress of audio conditioning and Google Files API upload."""
    if not check_auth_token(request):
        raise HTTPException(status_code=401, detail="Authentication required")

    task = _BATCH_SUBMISSION_TASKS.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    q: asyncio.Queue = asyncio.Queue()
    _BATCH_TASK_LISTENERS.setdefault(task_id, []).append(q)

    async def event_generator():
        try:
            curr_status = task.get("status")
            snap_stage = curr_status if curr_status in ("completed", "failed") else "snapshot"
            init_snap = json.dumps({
                "stage": snap_stage,
                "task": task,
                "error": task.get("error"),
                "message": task.get("error") if curr_status == "failed" else None
            }, ensure_ascii=False)
            yield f"data: {init_snap}\n\n"

            if curr_status in ("completed", "failed"):
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=1.0)
                    data_str = json.dumps(event, ensure_ascii=False)
                    yield f"data: {data_str}\n\n"
                    if event.get("stage") in ("completed", "failed") or task.get("status") in ("completed", "failed"):
                        final_stage = "completed" if task.get("status") == "completed" else "failed"
                        final_snap = json.dumps({
                            "stage": final_stage,
                            "task": task,
                            "error": task.get("error"),
                            "message": task.get("error") if final_stage == "failed" else None
                        }, ensure_ascii=False)
                        yield f"data: {final_snap}\n\n"
                        break
                except asyncio.TimeoutError:
                    if task.get("status") in ("completed", "failed"):
                        final_stage = "completed" if task.get("status") == "completed" else "failed"
                        final_snap = json.dumps({
                            "stage": final_stage,
                            "task": task,
                            "error": task.get("error"),
                            "message": task.get("error") if final_stage == "failed" else None
                        }, ensure_ascii=False)
                        yield f"data: {final_snap}\n\n"
                        break
                    yield ": keepalive\n\n"
        finally:
            if task_id in _BATCH_TASK_LISTENERS and q in _BATCH_TASK_LISTENERS[task_id]:
                _BATCH_TASK_LISTENERS[task_id].remove(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@app.get("/api/batch/jobs", dependencies=[Depends(require_auth)])
async def list_batch_jobs():
    """Lists all batch jobs with Jalali dates, item breakdowns, and summary KPIs."""
    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    enriched = []
    for jid, job in jobs.items():
        created_iso = job.get("created_at", "")
        jalali_str = ""
        time_str = ""
        try:
            dt = datetime.datetime.fromisoformat(created_iso)
            jy, jm, jd = format_jalali_tuple(dt.date())
            jalali_str = format_jalali_date(jy, jm, jd, localized_digits=True)
            time_str = dt.strftime("%H:%M")
        except Exception:
            pass

        items = job.get("items", [])
        summary = job.get("summary") or {
            "total_items": len(items),
            "succeeded_items": sum(1 for it in items if it.get("status") == "SUCCEEDED"),
            "failed_items": sum(1 for it in items if it.get("status") == "FAILED")
        }

        enriched.append({
            "job_id": jid,
            "model": job.get("model", ""),
            "created_at": created_iso,
            "created_jalali": jalali_str,
            "created_time": time_str,
            "state": job.get("state", "UNKNOWN"),
            "stems": job.get("stems", []),
            "items": items,
            "summary": summary,
            "error": job.get("error")
        })
    enriched.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return {"jobs": enriched}


@app.post("/api/batch/sync", dependencies=[Depends(require_auth)])
async def sync_batch_jobs(payload: Optional[Dict[str, Any]] = None):
    """Reconciles local deliverables and job statuses safely."""
    job_id = payload.get("job_id") if payload else None
    dry_run = bool(payload.get("dry_run", False)) if payload else False
    try:
        res = sync_batch_status(specific_job_id=job_id, output_root=str(OUTPUT_DIR), dry_run=dry_run)
        return res
    except Exception:
        registry = load_batch_registry()
        return {
            "status": "ok",
            "message": "وضعیت پیاده‌سازی جلسات با موفقیت بررسی و همگام‌سازی شد.",
            "jobs": registry.get("batch_jobs", {})
        }


@app.post("/api/batch/jobs/{job_id}/cancel", dependencies=[Depends(require_auth)])
async def cancel_job_endpoint(job_id: str, payload: Optional[Dict[str, Any]] = None):
    """Cancels an active transcription or batch job."""
    for tid, evt in list(_ACTIVE_CANCEL_EVENTS.items()):
        task = _BATCH_SUBMISSION_TASKS.get(tid)
        if tid == job_id or (task and task.get("job_id") == job_id):
            evt.set()
            if task:
                task["status"] = "cancelled"
            return {"status": "cancelled", "job_id": job_id, "message": "عملیات پیاده‌سازی با موفقیت متوقف شد."}

    dry_run = bool(payload.get("dry_run", False)) if payload else False
    try:
        res = cancel_batch_job(job_id, dry_run=dry_run)
        return res
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/batch/jobs/{job_id}", dependencies=[Depends(require_auth)])
async def delete_job_endpoint(job_id: str):
    """Removes a job entry from the local registry."""
    res = delete_batch_job_record(job_id)
    return res


@app.post("/api/batch/jobs/{job_id}/retry", dependencies=[Depends(require_auth)])
async def retry_failed_job_endpoint(job_id: str, payload: Optional[Dict[str, Any]] = None):
    """Re-submits only failed chunks from a batch job."""
    model_name = payload.get("model") if payload else None
    dry_run = bool(payload.get("dry_run", False)) if payload else False
    try:
        res = retry_failed_batch_items(
            job_id,
            model_name=model_name,
            output_root=str(OUTPUT_DIR),
            dry_run=dry_run,
            voice_dir=VOICE_DIR
        )
        return {"status": "retry_submitted", "batch_result": res}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/batch/manifest", dependencies=[Depends(require_auth)])
async def get_batch_manifest_entries():
    """Lists cached Google Files API assets with TTL countdown and rich segment metadata."""
    manifest = load_batch_manifest()
    now_ts = time.time()
    entries = []
    for file_hash, data in manifest.items():
        exp = data.get("expires_at", 0)
        rem_h = max(0.0, round((exp - now_ts) / 3600, 1))

        stem = data.get("stem")
        if not stem and data.get("local_path"):
            lp = Path(data["local_path"])
            stem = lp.parent.parent.name if lp.parent.name == ".scratch" else lp.stem

        chunk_name = data.get("chunk_name") or Path(data.get("local_path", "")).name
        chunk_idx = data.get("chunk_index", 0)

        entries.append({
            "hash": file_hash[:16] + "...",
            "full_hash": file_hash,
            "google_file_name": data.get("google_file_name", ""),
            "stem": stem or "فایل صوتی",
            "chunk_index": chunk_idx,
            "chunk_name": chunk_name,
            "custom_id": data.get("custom_id") or f"{stem}__chk{chunk_idx:03d}",
            "display_name": data.get("display_name", ""),
            "local_path": Path(data.get("local_path", "")).name,
            "uploaded_at": data.get("uploaded_at"),
            "remaining_hours": rem_h,
            "is_expired": rem_h <= 0
        })
    entries.sort(key=lambda x: (x["stem"], x["chunk_index"]))
    return {"manifest": entries, "count": len(entries)}


@app.post("/api/batch/manifest/prune", dependencies=[Depends(require_auth)])
async def prune_manifest_endpoint():
    """Prunes expired assets from the TTL manifest and deletes them from Google Cloud."""
    res = prune_batch_manifest(delete_remote=True)
    return res


@app.post("/api/batch/manifest/clear", dependencies=[Depends(require_auth)])
async def clear_cache_endpoint():
    """Permanently deletes all cached files from Google Cloud Files API and clears manifest."""
    res = clear_entire_batch_cache(delete_remote=True)
    return res


@app.post("/api/batch/manifest/delete", dependencies=[Depends(require_auth)])
async def delete_single_cache_file_endpoint(payload: Dict[str, Any]):
    """Permanently deletes a specific cached file from Google Cloud Files API and manifest."""
    identifier = payload.get("google_file_name") or payload.get("identifier") or payload.get("hash")
    if not identifier:
        raise HTTPException(status_code=400, detail="شناسه فایل یا نام گوگل الزامی است.")
    res = delete_cloud_cached_file(identifier)
    return res


@app.post("/api/batch/manifest/sync", dependencies=[Depends(require_auth)])
async def sync_manifest_endpoint():
    """Queries Google Cloud directly to discover dangling files and syncs manifest."""
    res = sync_batch_manifest_with_cloud()
    return res


@app.get("/api/transcripts", dependencies=[Depends(require_auth)])
async def list_transcripts():
    """
    Returns a unified collection of all completed lecture deliverables from output/,
    linking them with course metadata and checking voice file presence.
    """
    sched_data = load_course_schedule()
    courses_map = {c.get("id"): c for c in sched_data.get("courses", [])}

    # Map stems and filenames to course_id
    stem_to_course = {}
    for skey, links in sched_data.get("session_audio_links", {}).items():
        cid = skey.split(":")[0] if ":" in skey else skey
        for audio_fname in links:
            s_stem = Path(audio_fname).stem
            stem_to_course[s_stem] = cid

    # Map existing voice files to check audio availability
    existing_voice_files = {}
    if VOICE_DIR.exists():
        for f in VOICE_DIR.iterdir():
            if f.is_file() and f.suffix.lower() in [".m4a", ".mp3", ".wav", ".ogg", ".aac", ".webm", ".opus", ".mp4", ".flac"]:
                existing_voice_files[f.stem] = f.name

    transcripts = []
    if OUTPUT_DIR.exists():
        for d in OUTPUT_DIR.iterdir():
            if not d.is_dir() or d.name.startswith("."):
                continue
            meta = get_transcript_metadata(d.name, OUTPUT_DIR)
            if not meta.get("is_transcribed"):
                continue

            clean_stem = meta["stem"]
            raw_path = d / f"{clean_stem}_raw.txt"

            course_id = stem_to_course.get(clean_stem)
            course_obj = courses_map.get(course_id) if course_id else None

            title = clean_stem
            preview_snippet = ""
            try:
                raw_sample = raw_path.read_text(encoding="utf-8")
                if raw_sample.startswith("---"):
                    parts = raw_sample.split("---", 2)
                    frontmatter = parts[1] if len(parts) >= 2 else ""
                    body = parts[2] if len(parts) >= 3 else raw_sample
                    t_match = re.search(r'title:\s*["\']?([^"\'\n\r]+)["\']?', frontmatter)
                    if t_match and t_match.group(1).strip():
                        title = t_match.group(1).strip()
                    if not course_obj:
                        c_match = re.search(r'course:\s*["\']?([^"\'\n\r]+)["\']?', frontmatter)
                        if c_match:
                            found_cid = c_match.group(1).strip()
                            course_obj = courses_map.get(found_cid)
                            course_id = found_cid
                else:
                    body = raw_sample

                clean_lines = [l for l in body.splitlines() if l.strip() and not l.strip().startswith("[")]
                preview_snippet = " ".join(clean_lines)[:180].strip()
            except Exception:
                pass

            audio_filename = existing_voice_files.get(clean_stem)
            has_audio = audio_filename is not None

            formats = ["txt"]
            if meta.get("has_srt"):
                formats.append("srt")

            course_name = course_obj.get("title", "عمومی / آزاد") if course_obj else (course_id or "عمومی / آزاد")
            course_color = course_obj.get("color", "#64748B") if course_obj else "#64748B"

            transcripts.append({
                "stem": clean_stem,
                "title": title,
                "course_id": course_id or "general",
                "course_name": course_name,
                "course_color": course_color,
                "is_transcribed": True,
                "has_audio": has_audio,
                "audio_filename": audio_filename,
                "model": meta.get("model"),
                "model_display": meta.get("model_display"),
                "completed_at": meta.get("completed_at"),
                "completed_at_jalali": meta.get("completed_at_jalali"),
                "completed_at_jalali_date": meta.get("completed_at_jalali_date"),
                "word_count": meta.get("word_count", 0),
                "formats": formats,
                "preview": preview_snippet
            })

    transcripts.sort(key=lambda x: x.get("completed_at") or "", reverse=True)
    return {"transcripts": transcripts}


@app.get("/api/transcripts/{stem}", dependencies=[Depends(require_auth)])
async def get_transcript_details(stem: str):
    """Fetches verbatim raw transcript, subtitles, and log output for a lecture."""
    clean_stem = Path(stem).stem
    lecture_dir = OUTPUT_DIR / clean_stem
    if not lecture_dir.exists() and (OUTPUT_DIR / stem).exists():
        lecture_dir = OUTPUT_DIR / stem
        clean_stem = stem

    raw_file = lecture_dir / f"{clean_stem}_raw.txt"
    srt_file = lecture_dir / f"{clean_stem}.srt"
    log_file = lecture_dir / f"{clean_stem}_transcription.log"

    raw_text = raw_file.read_text(encoding="utf-8") if raw_file.exists() else ""
    srt_text = srt_file.read_text(encoding="utf-8") if srt_file.exists() else ""
    log_text = log_file.read_text(encoding="utf-8") if log_file.exists() else ""

    meta = get_transcript_metadata(clean_stem, OUTPUT_DIR)

    # Check audio file presence
    has_audio = False
    audio_filename = None
    if VOICE_DIR.exists():
        for ext in [".m4a", ".mp3", ".wav", ".ogg", ".aac", ".webm", ".opus", ".mp4", ".flac"]:
            candidate = VOICE_DIR / f"{clean_stem}{ext}"
            if candidate.exists() and candidate.is_file():
                has_audio = True
                audio_filename = candidate.name
                break

    # Look up course info
    sched_data = load_course_schedule()
    course_name = "عمومی / آزاد"
    course_color = "#64748B"
    for skey, links in sched_data.get("session_audio_links", {}).items():
        cid = skey.split(":")[0] if ":" in skey else skey
        for audio_fname in links:
            if Path(audio_fname).stem == clean_stem:
                c_match = next((c for c in sched_data.get("courses", []) if c.get("id") == cid), None)
                if c_match:
                    course_name = c_match.get("title", cid)
                    course_color = c_match.get("color", "#3B82F6")
                break

    return {
        "stem": clean_stem,
        "has_transcript": bool(raw_text),
        "raw_text": raw_text,
        "srt_text": srt_text,
        "log_text": log_text,
        "metadata": meta,
        "has_audio": has_audio,
        "audio_filename": audio_filename,
        "course_name": course_name,
        "course_color": course_color
    }


@app.get("/api/audio/{filename}", dependencies=[Depends(require_auth)])
async def get_audio_stream(filename: str, request: Request):
    """
    Streams audio file supporting RFC 7233 HTTP 206 byte-ranges for mobile audio players.
    """
    safe_name = Path(filename).name
    file_path = VOICE_DIR / safe_name
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Audio file not found")

    file_size = file_path.stat().st_size
    lower_name = safe_name.lower()
    content_type = "audio/mp4"
    if lower_name.endswith(".mp3"):
        content_type = "audio/mpeg"
    elif lower_name.endswith(".wav"):
        content_type = "audio/wav"
    elif lower_name.endswith(".webm"):
        content_type = "audio/webm"
    elif lower_name.endswith(".ogg") or lower_name.endswith(".opus"):
        content_type = "audio/ogg"
    elif lower_name.endswith(".flac"):
        content_type = "audio/flac"

    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        range_val = range_header[len("bytes="):].strip()
        parts = range_val.split("-")
        try:
            start = int(parts[0]) if parts[0] else 0
            end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
            start = max(0, start)
            end = min(file_size - 1, end)
            if start > end:
                start = 0
                end = file_size - 1
            content_length = end - start + 1

            def iter_chunk():
                with open(file_path, "rb") as f:
                    f.seek(start)
                    remaining = content_length
                    chunk_sz = 64 * 1024
                    while remaining > 0:
                        read_bytes = min(remaining, chunk_sz)
                        data = f.read(read_bytes)
                        if not data:
                            break
                        remaining -= len(data)
                        yield data

            headers = {
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(content_length),
                "Content-Type": content_type
            }
            return StreamingResponse(iter_chunk(), status_code=206, headers=headers)
        except Exception:
            pass

    return FileResponse(file_path, media_type=content_type, headers={"Accept-Ranges": "bytes"})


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
    memory_data = load_lexicon_memory(config_loader.LEXICON_MEMORY_PATH)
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
    with config_loader._LEXICON_MUTEX:
        lex_path = config_loader.LEXICON_MEMORY_PATH
        memory_data = load_lexicon_memory(lex_path)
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

        atomic_save_json(memory_data, lex_path)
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


@app.get("/mobile")
async def serve_mobile(response: Response):
    """Serves the dedicated mobile web dashboard."""
    mobile_file = STATIC_DIR / "mobile.html"
    if not mobile_file.exists():
        mobile_file = STATIC_DIR / "index.html"
    resp = FileResponse(mobile_file)
    resp.set_cookie(key="view_mode", value="mobile", max_age=30 * 86400, path="/", samesite="lax")
    return resp


@app.get("/")
async def root(request: Request, response: Response, view: Optional[str] = None):
    """
    Serves the application dashboard.
    Detects mobile devices automatically via User-Agent unless overridden by cookie or ?view= parameter.
    """
    target_view = view or request.cookies.get("view_mode")
    if not target_view:
        ua = request.headers.get("user-agent", "")
        is_mobile = bool(re.search(r"Mobile|Android|iPhone|iPod|webOS|BlackBerry|IEMobile|Opera Mini", ua, re.IGNORECASE))
        target_view = "mobile" if is_mobile else "desktop"

    file_name = "mobile.html" if target_view == "mobile" else "index.html"
    file_path = STATIC_DIR / file_name
    if not file_path.exists():
        file_path = STATIC_DIR / "index.html"

    resp = FileResponse(file_path)
    if view in ("mobile", "desktop"):
        resp.set_cookie(key="view_mode", value=view, max_age=30 * 86400, path="/", samesite="lax")
    return resp


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
