#!/usr/bin/env python3
"""
server.py - FastAPI Control Center for Academic Lecture Transcription System

Exposes REST APIs, authentication, mobile chunked audio ingress, Jalali timetable
management, disconnected batch control, and static web dashboard files.
"""

import asyncio
from collections import deque
import datetime
import hashlib
import hmac
import importlib.util
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import secrets
import shutil
import subprocess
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
    add_custom_session,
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
    update_semester_settings,
)
from jalali_utils import (
    format_jalali_date,
    get_jalali_day_of_week,
    get_persian_day_name,
)
from geo_guard import (
    GeoCheckFailedException,
    IranianIPBlockedException,
    clear_geo_cache,
    is_geo_guard_enabled,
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
    get_supported_models,
    get_whisper_models,
    load_batch_manifest,
    load_batch_registry,
    load_lexicon_memory,
    prune_batch_manifest,
    reset_genai_client,
    retry_failed_batch_items,
    submit_batch_pipeline,
    submit_direct_pipeline,
    sync_batch_manifest_with_cloud,
    sync_batch_status,
    test_gemini_connection,
    update_lexicon_with_audits,
)

AUTH_FILE = config_loader.AUTH_FILE_PATH
SESSIONS_FILE = config_loader.SESSIONS_FILE_PATH
VOICE_DIR = config_loader.VOICE_DIR
OUTPUT_DIR = config_loader.OUTPUT_DIR
USER_SETTINGS_FILE_PATH = config_loader.USER_SETTINGS_PATH
_SETTINGS_MUTEX = threading.Lock()
_AUTH_MUTEX = threading.Lock()
_SESSIONS_MUTEX = threading.Lock()
SESSION_TTL_SEC = 30 * 86400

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

# Structured logging with rotating file handler in DATA_DIR/server.log
logger = logging.getLogger("uni_transcript")
if not logger.handlers:
    logger.setLevel(logging.INFO)
    _fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    try:
        config_loader.DATA_DIR.mkdir(parents=True, exist_ok=True)
        _fh = RotatingFileHandler(
            config_loader.DATA_DIR / "server.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        _fh.setFormatter(_fmt)
        logger.addHandler(_fh)
    except Exception:
        pass
    _sh = logging.StreamHandler()
    _sh.setFormatter(_fmt)
    logger.addHandler(_sh)

ROOT_PATH = os.environ.get("ROOT_PATH", "").strip().rstrip("/")
ALLOWED_AUDIO_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mkv", ".webm", ".opus"}
UPLOAD_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
MAX_UPLOAD_CHUNK_BYTES = int(os.environ.get("MAX_UPLOAD_CHUNK_MB", "25")) * 1024 * 1024
MAX_UPLOAD_TOTAL_CHUNKS = int(os.environ.get("MAX_UPLOAD_TOTAL_CHUNKS", "500"))

app = FastAPI(title="Uni-Transcript Academic Control Center", root_path=ROOT_PATH)

_raw_origins = os.environ.get("ALLOWED_ORIGINS", "").strip()
_cors_kwargs: Dict[str, Any] = {
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if _raw_origins:
    _cors_kwargs["allow_origins"] = [o.strip() for o in _raw_origins.split(",") if o.strip()]
else:
    _cors_kwargs["allow_origin_regex"] = (
        r"^https?://(localhost|127\.0\.0\.1|\[::1\]|"
        r"192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?$"
    )
app.add_middleware(CORSMiddleware, **_cors_kwargs)


def check_ffmpeg_available() -> dict:
    """Checks whether ffmpeg and ffprobe binaries are available on system PATH."""
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    return {
        "ok": bool(ffmpeg_path and ffprobe_path),
        "ffmpeg": ffmpeg_path or "",
        "ffprobe": ffprobe_path or "",
    }


def is_local_whisper_available() -> bool:
    """Returns True if optional local `whisper` package is installed."""
    return importlib.util.find_spec("whisper") is not None


# ==============================================================================
# AUTHENTICATION, HASHED PIN, PERSISTED SESSIONS & RATE LIMITING
# ==============================================================================

_FAILED_ATTEMPTS: Dict[str, List[float]] = {}
_ACTIVE_SESSIONS: Dict[str, float] = {}  # token -> created_at


def _hash_pin(pin: str, salt_hex: str) -> str:
    dk = hashlib.scrypt(
        str(pin).encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return dk.hex()


def _load_persisted_sessions() -> None:
    """Loads non-expired session tokens from disk on startup."""
    with _SESSIONS_MUTEX:
        if not SESSIONS_FILE.exists():
            return
        try:
            data = json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                now = time.time()
                for tok, created in data.items():
                    try:
                        ts = float(created)
                        if now - ts < SESSION_TTL_SEC:
                            _ACTIVE_SESSIONS[str(tok)] = ts
                    except Exception:
                        pass
        except Exception:
            pass


def _save_persisted_sessions() -> None:
    """Atomically persists active non-expired sessions to disk."""
    with _SESSIONS_MUTEX:
        now = time.time()
        valid = {tok: ts for tok, ts in _ACTIVE_SESSIONS.items() if now - ts < SESSION_TTL_SEC}
        _ACTIVE_SESSIONS.clear()
        _ACTIVE_SESSIONS.update(valid)
        try:
            atomic_save_json(valid, SESSIONS_FILE)
        except Exception:
            pass


_load_persisted_sessions()


def ensure_auth_initialized(auth_path: Optional[Path] = None) -> dict:
    """
    Ensures `.web_auth.json` exists with a salted scrypt PIN hash.
    Seamlessly upgrades legacy plaintext `.web_auth.json` files on first access.
    """
    resolved = auth_path if auth_path is not None else AUTH_FILE
    with _AUTH_MUTEX:
        if resolved.exists():
            try:
                data = json.loads(resolved.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if data.get("pin_hash") and data.get("pin_salt"):
                        return data
                    # Legacy plaintext migration -> hash transparently
                    legacy_pin = str(data.get("pin", "123456")).strip() or "123456"
                    salt = secrets.token_hex(16)
                    upgraded = {
                        "pin_hash": _hash_pin(legacy_pin, salt),
                        "pin_salt": salt,
                        "is_default": (legacy_pin == "123456"),
                        "created_at": data.get("created_at", datetime.datetime.now().isoformat()),
                        "updated_at": datetime.datetime.now().isoformat(),
                    }
                    atomic_save_json(upgraded, resolved)
                    return upgraded
            except Exception:
                pass

        default_pin = "123456"
        salt = secrets.token_hex(16)
        fresh = {
            "pin_hash": _hash_pin(default_pin, salt),
            "pin_salt": salt,
            "is_default": True,
            "created_at": datetime.datetime.now().isoformat(),
        }
        atomic_save_json(fresh, resolved)
        return fresh


def get_or_create_pin() -> str:
    """Backward-compatible helper returning default PIN indicator and ensuring auth init."""
    data = ensure_auth_initialized()
    return "123456" if data.get("is_default") else "<configured>"


def verify_pin(entered_pin: str, auth_path: Optional[Path] = None) -> bool:
    """Constant-time verification of a PIN against stored scrypt hash."""
    data = ensure_auth_initialized(auth_path)
    salt = data.get("pin_salt", "")
    expected_hash = data.get("pin_hash", "")
    if not salt or not expected_hash:
        return False
    candidate_hash = _hash_pin(str(entered_pin).strip(), salt)
    return hmac.compare_digest(candidate_hash, expected_hash)


def set_new_pin(new_pin: str, auth_path: Optional[Path] = None) -> dict:
    """Updates the stored PIN with a fresh random salt and scrypt hash."""
    cleaned = str(new_pin or "").strip()
    if len(cleaned) < 4 or len(cleaned) > 16 or not cleaned.isdigit():
        raise ValueError("PIN must be 4 to 16 digits.")
    resolved = auth_path if auth_path is not None else AUTH_FILE
    with _AUTH_MUTEX:
        salt = secrets.token_hex(16)
        record = {
            "pin_hash": _hash_pin(cleaned, salt),
            "pin_salt": salt,
            "is_default": (cleaned == "123456"),
            "updated_at": datetime.datetime.now().isoformat(),
        }
        atomic_save_json(record, resolved)
        return record


def _get_client_ip(request: Request) -> str:
    trust_proxy = os.environ.get("TRUST_PROXY_HEADERS", "false").strip().lower() in ("1", "true", "yes")
    if trust_proxy:
        xff = request.headers.get("X-Forwarded-For", "").strip()
        if xff:
            return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_auth_token(request: Request) -> bool:
    """Validates session token from cookie or Authorization header (with TTL check)."""
    token = request.cookies.get("uni_session")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    if not token and request.url.path.startswith("/api/batch/events/"):
        # SSE EventSource fallback only for event stream path
        token = request.query_params.get("token")

    if not token:
        return False
    created = _ACTIVE_SESSIONS.get(token)
    if created is None:
        return False
    if time.time() - created >= SESSION_TTL_SEC:
        _ACTIVE_SESSIONS.pop(token, None)
        _save_persisted_sessions()
        return False
    return True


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

@app.get("/healthz")
async def healthz():
    """Lightweight unauthenticated liveness & dependency preflight check."""
    ff = check_ffmpeg_available()
    return {
        "status": "ok",
        "ffmpeg_ok": ff["ok"],
        "whisper_available": is_local_whisper_available(),
    }


@app.post("/api/auth/login")
async def login(request: Request, payload: Dict[str, str], response: Response):
    """Authenticates user PIN with brute-force rate limiting and persisted TTL session."""
    client_ip = _get_client_ip(request)
    now = time.time()

    attempts = _FAILED_ATTEMPTS.get(client_ip, [])
    attempts = [t for t in attempts if now - t < 600]
    _FAILED_ATTEMPTS[client_ip] = attempts

    if len(attempts) >= 5:
        logger.warning("Rate limit triggered for client %s", client_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please wait 10 minutes before retrying."
        )

    entered_pin = str(payload.get("pin", "")).strip()

    if not verify_pin(entered_pin):
        _FAILED_ATTEMPTS[client_ip].append(now)
        remaining = 5 - len(_FAILED_ATTEMPTS[client_ip])
        logger.warning("Failed PIN attempt from %s (%d remaining)", client_ip, remaining)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Incorrect PIN. {remaining} attempt(s) remaining."
        )

    _FAILED_ATTEMPTS[client_ip] = []
    session_token = secrets.token_hex(24)
    _ACTIVE_SESSIONS[session_token] = now
    _save_persisted_sessions()

    https_only = os.environ.get("HTTPS_ONLY", "false").strip().lower() in ("1", "true", "yes")
    is_secure = https_only or (request.url.scheme == "https")

    response.set_cookie(
        key="uni_session",
        value=session_token,
        httponly=True,
        secure=is_secure,
        max_age=SESSION_TTL_SEC,
        samesite="lax"
    )

    return {"status": "authenticated", "token": session_token}


@app.post("/api/auth/change-pin", dependencies=[Depends(require_auth)])
async def change_pin(payload: Dict[str, str]):
    """Changes the dashboard PIN after verifying the current PIN."""
    current_pin = str(payload.get("current_pin", "")).strip()
    new_pin = str(payload.get("new_pin", "")).strip()
    if not verify_pin(current_pin):
        raise HTTPException(status_code=400, detail="Current PIN is incorrect.")
    try:
        set_new_pin(new_pin)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "message": "PIN updated successfully."}


@app.get("/api/auth/verify")
async def verify_auth(request: Request):
    """Checks whether current client session is authenticated."""
    is_auth = check_auth_token(request)
    app_cfg = config_loader.load_app_config()
    return {
        "authenticated": is_auth,
        "ui_language": app_cfg.get("ui_language", "en"),
        "calendar_system": app_cfg.get("calendar_system", "gregorian"),
        "setup_completed": bool(app_cfg.get("setup_completed", False)),
    }


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    """Terminates active session and removes session cookie."""
    token = request.cookies.get("uni_session")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    if token and token in _ACTIVE_SESSIONS:
        del _ACTIVE_SESSIONS[token]
        _save_persisted_sessions()
    response.delete_cookie(key="uni_session")
    return {"status": "logged_out"}


@app.get("/api/status")
async def get_system_status(request: Request, force_geo: bool = False):
    """
    Returns lightweight public bootstrap metadata when unauthenticated.
    Returns full Geo-Guard, FFmpeg preflight, and batch job summary when authenticated.
    """
    app_cfg = config_loader.load_app_config()
    ff = check_ffmpeg_available()
    is_auth = check_auth_token(request)

    base_payload: Dict[str, Any] = {
        "status": "ok",
        "authenticated": is_auth,
        "root_path": ROOT_PATH,
        "ui_language": app_cfg.get("ui_language", "en"),
        "calendar_system": app_cfg.get("calendar_system", "gregorian"),
        "setup_completed": bool(app_cfg.get("setup_completed", False)),
        "geo_guard_enabled": bool(app_cfg.get("geo_guard_enabled", False)),
        "ffmpeg_ok": ff["ok"],
    }

    if not is_auth:
        return base_payload

    try:
        geo = verify_outbound_ip(force_refresh=force_geo)
        if geo.get("status") == "disabled":
            geo_status = {
                "status": "disabled",
                "enabled": False,
                "country": "N/A",
                "ip": "",
                "is_iran": False,
                "message": "Geo-Guard disabled",
            }
        else:
            geo_status = {
                "status": "ok",
                "enabled": True,
                "country": geo.get("country", "Unknown"),
                "ip": geo.get("ip", "0.0.0.0"),
                "is_iran": False,
                "message": f"Secure outbound IP verified: {geo.get('country')}",
            }
    except IranianIPBlockedException as e:
        geo_status = {
            "status": "blocked",
            "enabled": True,
            "country": "IR",
            "ip": "Blocked",
            "is_iran": True,
            "message": str(e),
        }
    except GeoCheckFailedException as e:
        geo_status = {
            "status": "warning",
            "enabled": True,
            "country": "Unknown",
            "ip": "Unknown",
            "is_iran": False,
            "message": str(e),
        }

    registry = load_batch_registry()
    jobs = registry.get("batch_jobs", {})
    pending_count = sum(1 for j in jobs.values() if "SUCCEEDED" not in str(j.get("state", "")))

    base_payload["geo"] = geo_status
    base_payload["ffmpeg"] = ff
    base_payload["batch_jobs"] = {
        "total": len(jobs),
        "pending": pending_count,
        "jobs": jobs,
    }
    return base_payload


# ==============================================================================
# APPLICATION CONFIGURATION, PROMPT STUDIO, MODEL CATALOG & ONBOARDING APIs
# ==============================================================================

@app.get("/api/config/app", dependencies=[Depends(require_auth)])
async def get_app_config_endpoint():
    """Returns full non-secret application settings, preflight checks, and auth status."""
    auth_info = ensure_auth_initialized()
    sched = load_course_schedule()
    return {
        "config": config_loader.get_public_app_config(),
        "semester": sched.get("semester", {}),
        "ffmpeg": check_ffmpeg_available(),
        "whisper_available": is_local_whisper_available(),
        "is_default_pin": bool(auth_info.get("is_default", False)),
    }


@app.put("/api/config/app", dependencies=[Depends(require_auth)])
async def update_app_config_endpoint(payload: Dict[str, Any]):
    """Updates global application settings (API key, language, calendar, Geo-Guard, defaults)."""
    allowed = {
        "setup_completed",
        "ui_language",
        "calendar_system",
        "week_start_day",
        "timezone",
        "geo_guard_enabled",
        "geo_guard_blocked_countries",
        "default_engine",
        "default_model",
        "default_whisper_model",
        "default_polish",
        "chunk_minutes",
        "audio_preprocess",
        "gemini_api_key",
    }
    filtered: Dict[str, Any] = {}
    for k, v in (payload or {}).items():
        if k not in allowed:
            continue
        if k == "geo_guard_blocked_countries":
            if isinstance(v, str):
                filtered[k] = [c.strip().upper() for c in v.split(",") if c.strip()]
            elif isinstance(v, list):
                filtered[k] = [str(c).strip().upper() for c in v if str(c).strip()]
        elif k == "chunk_minutes":
            try:
                filtered[k] = max(2, min(60, int(v)))
            except (ValueError, TypeError):
                pass
        elif k in ("geo_guard_enabled", "default_polish", "audio_preprocess", "setup_completed"):
            filtered[k] = bool(v)
        else:
            filtered[k] = v

    config_loader.save_app_config(filtered)
    if "gemini_api_key" in filtered:
        reset_genai_client()
    if "geo_guard_enabled" in filtered or "geo_guard_blocked_countries" in filtered:
        clear_geo_cache()

    # Keep semester calendar metadata synchronized when changed from Settings
    sem_sync = {}
    for sk in ("calendar_system", "week_start_day", "timezone"):
        if sk in filtered:
            sem_sync[sk] = filtered[sk]
    if sem_sync:
        try:
            update_semester_settings(sem_sync)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    return {"status": "ok", "config": config_loader.get_public_app_config()}


@app.post("/api/config/test-api-key", dependencies=[Depends(require_auth)])
async def test_api_key_endpoint(payload: Dict[str, Any]):
    """Tests a provided or stored Gemini API key."""
    candidate_key = str((payload or {}).get("api_key", "") or "").strip() or None
    if candidate_key and "..." in candidate_key and len(candidate_key) < 20:
        candidate_key = None
    res = await asyncio.to_thread(test_gemini_connection, candidate_key)
    return res


@app.post("/api/setup/complete", dependencies=[Depends(require_auth)])
async def complete_setup_wizard(payload: Dict[str, Any]):
    """Completes first-run onboarding wizard (language, calendar, optional API key, optional PIN, semester)."""
    data = payload or {}
    app_updates: Dict[str, Any] = {"setup_completed": True}
    for k in ("ui_language", "calendar_system", "week_start_day", "timezone", "geo_guard_enabled", "gemini_api_key"):
        if k in data and data[k] is not None:
            app_updates[k] = data[k]
    config_loader.save_app_config(app_updates)
    if "gemini_api_key" in app_updates:
        reset_genai_client()
    clear_geo_cache()

    new_pin = str(data.get("new_pin", "") or "").strip()
    if new_pin:
        try:
            set_new_pin(new_pin)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    sem_payload = {}
    for sk in ("name", "start_date", "end_date", "calendar_system", "week_start_day", "timezone"):
        key_in = f"semester_{sk}" if f"semester_{sk}" in data else sk
        if key_in in data and str(data[key_in] or "").strip():
            sem_payload[sk] = data[key_in]
    if sem_payload:
        try:
            update_semester_settings(sem_payload)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Apply matching prompt preset if requested
    preset = str(data.get("prompt_preset", "") or "").strip()
    if preset:
        config_loader.reset_prompts_config(preset_id=preset)

    return {"status": "ok", "config": config_loader.get_public_app_config()}


@app.put("/api/schedule/semester", dependencies=[Depends(require_auth)])
async def update_semester_endpoint(payload: Dict[str, Any]):
    """Updates global semester name, start/end dates, calendar system, week start, and timezone."""
    try:
        updated = update_semester_settings(payload or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    sem = updated.get("semester", {})
    app_sync = {}
    for k in ("calendar_system", "week_start_day", "timezone"):
        if k in sem:
            app_sync[k] = sem[k]
    if app_sync:
        config_loader.save_app_config(app_sync)

    return {"status": "ok", "semester": sem}


@app.post("/api/schedule/sessions/custom", dependencies=[Depends(require_auth)])
async def add_custom_session_endpoint(payload: Dict[str, Any]):
    """Adds an explicit ad-hoc or makeup session date to a course."""
    course_id = str((payload or {}).get("course_id", "")).strip()
    date_str = str((payload or {}).get("date", "")).strip()
    if not course_id or not date_str:
        raise HTTPException(status_code=400, detail="Missing course_id or date.")
    try:
        updated = add_custom_session(
            course_id=course_id,
            date_str=date_str,
            start_time=str(payload.get("start_time", "09:00")),
            end_time=str(payload.get("end_time", "10:30")),
            label=str(payload.get("label", "")),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "courses": updated.get("courses", [])}


@app.get("/api/config/prompts", dependencies=[Depends(require_auth)])
async def get_prompts_config_endpoint():
    """Returns global Stage 1, Stage 2, and Polish prompts along with available presets."""
    return {"prompts": config_loader.load_prompts_config()}


@app.put("/api/config/prompts", dependencies=[Depends(require_auth)])
async def update_prompts_config_endpoint(payload: Dict[str, Any]):
    """Updates global Stage 1, Stage 2, or Polish prompt templates."""
    updated = config_loader.save_prompts_config(payload or {})
    return {"status": "ok", "prompts": updated}


@app.post("/api/config/prompts/reset", dependencies=[Depends(require_auth)])
async def reset_prompts_config_endpoint(payload: Optional[Dict[str, Any]] = None):
    """Resets prompts to template default or applies a named preset."""
    preset_id = str((payload or {}).get("preset_id", "") or "").strip() or None
    updated = config_loader.reset_prompts_config(preset_id=preset_id)
    return {"status": "ok", "prompts": updated}


@app.get("/api/config/models", dependencies=[Depends(require_auth)])
async def get_models_config_endpoint():
    """Returns editable Gemini & Local Whisper model catalog."""
    return {
        "models_config": config_loader.load_models_config(),
        "whisper_available": is_local_whisper_available(),
    }


@app.put("/api/config/models", dependencies=[Depends(require_auth)])
async def update_models_config_endpoint(payload: Dict[str, Any]):
    """Saves updated Gemini & Whisper model catalog."""
    try:
        updated = config_loader.save_models_config(payload or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if updated.get("default_model"):
        config_loader.save_app_config({"default_model": updated["default_model"]})
    return {"status": "ok", "models_config": updated}


@app.post("/api/config/models/reset", dependencies=[Depends(require_auth)])
async def reset_models_config_endpoint():
    """Resets model catalog to default template."""
    updated = config_loader.reset_models_config()
    return {"status": "ok", "models_config": updated}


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

_RICH_COURSE_AI_FIELDS = (
    "description",
    "language",
    "aliases",
    "filename_keywords",
    "whisper_prompt",
    "glossary",
    "base_lexicon",
    "custom_stage1_prompt",
    "custom_stage2_prompt",
)


def _extract_ai_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {k: payload[k] for k in _RICH_COURSE_AI_FIELDS if k in payload}


def _enrich_courses_with_ai_meta(courses: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cfg_courses = config_loader.load_courses_config().get("courses", {})
    enriched = []
    for c in courses:
        cid = str(c.get("id", "")).strip().lower()
        meta = cfg_courses.get(cid, {}) if isinstance(cfg_courses, dict) else {}
        merged = dict(c)
        merged.setdefault("schedule_mode", "weekly")
        merged.setdefault("start_date", "")
        merged.setdefault("end_date", "")
        merged.setdefault("week_parity", 0)
        merged.setdefault("custom_dates", [])
        merged["description"] = meta.get("description", "")
        merged["language"] = meta.get("language", "")
        merged["aliases"] = meta.get("aliases", [cid] if cid else [])
        merged["filename_keywords"] = meta.get("filename_keywords", [])
        merged["whisper_prompt"] = meta.get("whisper_prompt", "")
        merged["glossary"] = meta.get("glossary", "")
        merged["base_lexicon"] = meta.get("base_lexicon", [])
        merged["custom_stage1_prompt"] = meta.get("custom_stage1_prompt", "")
        merged["custom_stage2_prompt"] = meta.get("custom_stage2_prompt", "")
        enriched.append(merged)
    return enriched


@app.get("/api/courses", dependencies=[Depends(require_auth)])
async def get_courses_list():
    """Returns configured courses enriched with AI metadata, timing bounds, and semester config."""
    sched_data = load_course_schedule()
    return {
        "courses": _enrich_courses_with_ai_meta(sched_data.get("courses", [])),
        "semester": sched_data.get("semester", {})
    }


@app.post("/api/courses", dependencies=[Depends(require_auth)])
async def create_course(payload: Dict[str, Any]):
    """Creates a new academic course with timetable/date bounds and AI metadata."""
    try:
        updated = add_course(payload)
        courses = updated.get("courses", [])
        if courses:
            created = courses[-1]
            config_loader.sync_course_to_configs(
                created["id"],
                created.get("title", created["id"]),
                extra_fields=_extract_ai_fields(payload),
            )
        return {"status": "created", "courses": _enrich_courses_with_ai_meta(courses)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/api/courses/{course_id}", dependencies=[Depends(require_auth)])
async def edit_course(course_id: str, payload: Dict[str, Any]):
    """Updates course metadata, timing/date bounds, slots, and AI prompts/lexicon."""
    try:
        updated = update_course(course_id, payload)
        courses = updated.get("courses", [])
        target = next((c for c in courses if c.get("id") == course_id), None)
        if target:
            config_loader.sync_course_to_configs(
                course_id,
                target.get("title", course_id),
                extra_fields=_extract_ai_fields(payload),
            )
        return {"status": "updated", "courses": _enrich_courses_with_ai_meta(courses)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/courses/{course_id}", dependencies=[Depends(require_auth)])
async def remove_course(course_id: str):
    """Deletes a course from the schedule while preserving lexicon and config entries."""
    if course_id.strip().lower() == "general":
        raise HTTPException(status_code=400, detail="Cannot delete the general course.")
    try:
        updated = delete_course(course_id)
        return {"status": "deleted", "courses": _enrich_courses_with_ai_meta(updated.get("courses", []))}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/schedule/override", dependencies=[Depends(require_auth)])
async def override_session(payload: Dict[str, Any]):
    """Sets or clears class cancellation status for a session."""
    course_id = payload.get("course_id")
    date_jalali = payload.get("date_jalali")
    session_key = payload.get("session_key")
    is_cancelled = bool(payload.get("is_cancelled", True))
    reason = payload.get("reason", "Cancelled / Holiday")

    if not session_key and (not course_id or not date_jalali):
        raise HTTPException(status_code=400, detail="Missing course_id or date_jalali")

    updated = toggle_session_cancellation(
        course_id or "", date_jalali or "", is_cancelled, reason, session_key=session_key
    )
    return {"status": "ok", "overrides": updated.get("session_overrides", {})}


@app.post("/api/sessions/link", dependencies=[Depends(require_auth)])
async def link_session_audio(payload: Dict[str, Any]):
    """Links one or more audio files to a specific course date slot."""
    course_id = payload.get("course_id")
    date_jalali = payload.get("date_jalali")
    session_key = payload.get("session_key")
    audio_files = payload.get("audio_files", [])
    replace = bool(payload.get("replace", False))

    if not session_key and (not course_id or not date_jalali):
        raise HTTPException(status_code=400, detail="Missing course_id or date_jalali")

    updated = link_audio_to_session(
        course_id or "", date_jalali or "", audio_files, replace=replace, session_key=session_key
    )
    return {"status": "ok", "links": updated.get("session_audio_links", {})}


@app.post("/api/sessions/unlink", dependencies=[Depends(require_auth)])
async def unlink_session_audio(payload: Dict[str, Any]):
    """Unlinks a specific audio file from a course date slot."""
    course_id = payload.get("course_id")
    date_jalali = payload.get("date_jalali")
    session_key = payload.get("session_key")
    audio_file = payload.get("audio_file")

    if not audio_file or (not session_key and (not course_id or not date_jalali)):
        raise HTTPException(status_code=400, detail="Missing course_id, date_jalali, or audio_file")

    updated = unlink_audio_from_session(
        course_id or "", date_jalali or "", audio_file, session_key=session_key
    )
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


def _validate_upload_id(upload_id: str) -> str:
    clean = str(upload_id or "").strip()
    if not UPLOAD_ID_PATTERN.fullmatch(clean):
        raise HTTPException(status_code=400, detail="Invalid upload_id format.")
    return clean


def _ensure_within_dir(target: Path, base_dir: Path) -> Path:
    resolved_base = base_dir.resolve()
    resolved_target = target.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise HTTPException(status_code=400, detail="Invalid path.")
    return resolved_target


@app.post("/api/upload", dependencies=[Depends(require_auth)])
async def upload_audio_chunk(
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    filename: str = Form(...),
    chunk_file: UploadFile = File(...)
):
    """
    Receives sliced audio uploads (2-5MB blocks) with strict upload_id sanitization,
    audio extension allowlisting, chunk size caps, and thread-safe atomic assembly.
    """
    clean_upload_id = _validate_upload_id(upload_id)
    if total_chunks < 1 or total_chunks > MAX_UPLOAD_TOTAL_CHUNKS or chunk_index < 0 or chunk_index >= total_chunks:
        raise HTTPException(status_code=400, detail="Invalid chunk_index or total_chunks.")

    safe_name = Path(filename).name
    if not safe_name or Path(safe_name).suffix.lower() not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported audio file extension.")

    staging_dir = _ensure_within_dir(VOICE_DIR / f".upload_{clean_upload_id}", VOICE_DIR)
    staging_dir.mkdir(parents=True, exist_ok=True)

    content = await chunk_file.read(MAX_UPLOAD_CHUNK_BYTES + 1)
    if len(content) > MAX_UPLOAD_CHUNK_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded chunk exceeds maximum allowed size.")

    # Atomic slice write using .tmp then rename
    tmp_part = staging_dir / f"slice_{chunk_index:05d}.tmp"
    part_path = staging_dir / f"slice_{chunk_index:05d}.part"
    with open(tmp_part, "wb") as f:
        f.write(content)
    os.replace(tmp_part, part_path)

    # Acquire lock for this upload_id to prevent concurrent assembly race
    if clean_upload_id not in _UPLOAD_LOCKS:
        _UPLOAD_LOCKS[clean_upload_id] = asyncio.Lock()

    async with _UPLOAD_LOCKS[clean_upload_id]:
        parts = list(staging_dir.glob("slice_*.part"))
        if len(parts) == total_chunks:
            target_path = _ensure_within_dir(VOICE_DIR / safe_name, VOICE_DIR)
            if target_path.exists():
                stem = Path(safe_name).stem
                ext = Path(safe_name).suffix
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                safe_name = f"{stem}_{ts}{ext}"
                target_path = _ensure_within_dir(VOICE_DIR / safe_name, VOICE_DIR)

            def _assemble_file() -> int:
                parts.sort(key=lambda p: p.name)
                with open(target_path, "wb") as out_f:
                    for p in parts:
                        with open(p, "rb") as in_f:
                            shutil.copyfileobj(in_f, out_f)
                shutil.rmtree(staging_dir, ignore_errors=True)
                return target_path.stat().st_size

            final_bytes = await asyncio.to_thread(_assemble_file)
            _UPLOAD_LOCKS.pop(clean_upload_id, None)
            logger.info("Assembled uploaded audio file: %s (%d chunks, %d bytes)", safe_name, total_chunks, final_bytes)

            return {
                "status": "complete",
                "filename": safe_name,
                "size_mb": round(final_bytes / (1024 * 1024), 2)
            }

        return {"status": "chunk_received", "chunk_index": chunk_index, "received_so_far": len(parts)}


@app.post("/api/upload/abort", dependencies=[Depends(require_auth)])
async def abort_audio_upload(upload_id: str = Form(...)):
    """Safely cleans up an aborted upload staging directory."""
    clean_upload_id = _validate_upload_id(upload_id)
    staging_dir = _ensure_within_dir(VOICE_DIR / f".upload_{clean_upload_id}", VOICE_DIR)
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    _UPLOAD_LOCKS.pop(clean_upload_id, None)
    return {"status": "aborted", "upload_id": clean_upload_id}


# ==============================================================================
# BATCH PROCESSING HUB & ASYNC SUBMISSION TASK MANAGER (OPTION #1 DIRECT SERIAL)
# ==============================================================================

_BATCH_SUBMISSION_TASKS: Dict[str, Dict[str, Any]] = {}
_BATCH_TASK_LISTENERS: Dict[str, List[asyncio.Queue]] = {}
_ACTIVE_CANCEL_EVENTS: Dict[str, threading.Event] = {}
_JOB_QUEUE_LOCK = threading.Lock()
_JOB_FIFO_QUEUE: deque = deque()
_JOB_WORKER_ACTIVE = False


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
    cancel_event: Optional[threading.Event] = None,
    polish: bool = False,
    chunk_minutes: int = 15,
    engine: str = "gemini",
):
    def callback(event_dict):
        broadcast_batch_event(task_id, event_dict, loop=loop)

    try:
        if engine == "whisper_local":
            if not is_local_whisper_available():
                raise RuntimeError("Local Whisper is not installed. Run: pip install -r requirements-whisper.txt")
            whisper_key = "v3" if "v3" in str(model_name).lower() and "turbo" not in str(model_name).lower() else "turbo"
            for idx, audio_p in enumerate(audio_paths):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled by user.")
                callback({
                    "stage": "progress",
                    "percent": int((idx / max(1, len(audio_paths))) * 90),
                    "message": f"[Whisper Local] Transcribing {audio_p.name} ({idx + 1}/{len(audio_paths)})...",
                })
                cmd = [
                    sys.executable,
                    str(config_loader.BASE_DIR / "transcribe.py"),
                    str(audio_p),
                    "--course",
                    course_key if course_key != "auto" else "general",
                    "--model",
                    whisper_key,
                    "--out-dir",
                    str(OUTPUT_DIR),
                    "--enhance",
                    "--force",
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
                if proc.returncode != 0:
                    raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "Whisper local run failed")
            res = {"job_id": f"whisper_{int(time.time())}", "model": f"whisper-{whisper_key}", "state": "JOB_STATE_SUCCEEDED"}
        else:
            res = submit_direct_pipeline(
                audio_files=audio_paths,
                course_key=course_key,
                model_name=model_name,
                output_root=str(OUTPUT_DIR),
                segment_time_sec=max(120, int(chunk_minutes) * 60),
                dry_run=dry_run,
                progress_callback=callback,
                auto_fallback=auto_fallback,
                candidate_models=candidate_models,
                cancel_event=cancel_event,
                resume=True,
                polish=polish,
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
                "message": f"Transcription completed with {winning_model}."
            }, loop=loop)
    except InterruptedError:
        task = _BATCH_SUBMISSION_TASKS.get(task_id)
        if task:
            task["status"] = "cancelled"
            broadcast_batch_event(task_id, {
                "stage": "failed",
                "error": "Cancelled by user.",
                "message": "Transcription cancelled."
            }, loop=loop)
    except Exception as e:
        task = _BATCH_SUBMISSION_TASKS.get(task_id)
        if task:
            task["status"] = "failed"
            task["error"] = str(e)
            broadcast_batch_event(task_id, {
                "stage": "failed",
                "error": str(e),
                "message": f"Transcription error: {e}"
            }, loop=loop)
    finally:
        _ACTIVE_CANCEL_EVENTS.pop(task_id, None)


@app.get("/api/batch/models", dependencies=[Depends(require_auth)])
async def get_supported_batch_models():
    """Returns dynamic Gemini & Local Whisper model catalog + pipeline defaults."""
    app_cfg = config_loader.load_app_config()
    return {
        "models": get_supported_models(),
        "whisper_models": get_whisper_models(),
        "whisper_available": is_local_whisper_available(),
        "default_engine": app_cfg.get("default_engine", "gemini"),
        "default_model": app_cfg.get("default_model", DEFAULT_MODEL),
        "default_polish": bool(app_cfg.get("default_polish", False)),
        "chunk_minutes": int(app_cfg.get("chunk_minutes", 15)),
    }


def _fifo_job_worker_loop():
    """Single-worker FIFO loop draining queued transcription jobs serially."""
    global _JOB_WORKER_ACTIVE
    while True:
        with _JOB_QUEUE_LOCK:
            if not _JOB_FIFO_QUEUE:
                _JOB_WORKER_ACTIVE = False
                return
            job_args = _JOB_FIFO_QUEUE.popleft()
            for pos, queued_item in enumerate(_JOB_FIFO_QUEUE, start=1):
                q_task = _BATCH_SUBMISSION_TASKS.get(queued_item[0])
                if q_task and q_task.get("status") == "queued":
                    q_task["queue_position"] = pos

        task_id = job_args[0]
        task = _BATCH_SUBMISSION_TASKS.get(task_id)
        if not task or task.get("status") == "cancelled":
            continue
        task["status"] = "running"
        task["queue_position"] = 0
        task["updated_at"] = time.time()
        logger.info("Starting transcription task %s (%s)", task_id, task.get("engine"))
        run_batch_submission_worker(*job_args)


@app.get("/api/batch/queue", dependencies=[Depends(require_auth)])
async def get_batch_queue_state():
    """Returns currently running task and FIFO queued tasks."""
    running = next(
        (t for t in _BATCH_SUBMISSION_TASKS.values() if t.get("status") in ("running", "waiting_for_vpn")),
        None,
    )
    queued = [t for t in _BATCH_SUBMISSION_TASKS.values() if t.get("status") == "queued"]
    return {"running": running, "queued": queued, "queued_count": len(queued)}


@app.post("/api/batch/submit", dependencies=[Depends(require_auth)])
async def trigger_batch_job(payload: Dict[str, Any]):
    """
    Initiates or FIFO-queues serial chunk-by-chunk transcription (Gemini Cloud or Local Whisper).
    Never rejects a second submission with 409; queues cleanly behind the active job.
    """
    global _JOB_WORKER_ACTIVE
    app_cfg = config_loader.load_app_config()
    audio_names = payload.get("audio_files", [])
    engine = str(payload.get("engine") or app_cfg.get("default_engine", "gemini")).strip().lower()
    model_name = payload.get("model") or app_cfg.get("default_model", DEFAULT_MODEL)
    course_key = payload.get("course", "auto")
    dry_run = bool(payload.get("dry_run", False))
    auto_fallback = bool(payload.get("auto_fallback", True))
    models_order = payload.get("models_order", None)
    polish = bool(payload.get("polish", app_cfg.get("default_polish", False)))
    try:
        chunk_minutes = max(2, min(60, int(payload.get("chunk_minutes", app_cfg.get("chunk_minutes", 15)))))
    except (ValueError, TypeError):
        chunk_minutes = 15

    if not dry_run and engine != "whisper_local":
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
        raise HTTPException(status_code=400, detail="No valid audio files selected.")

    task_id = f"task_{int(time.time())}_{secrets.token_hex(4)}"
    cancel_event = threading.Event()
    _ACTIVE_CANCEL_EVENTS[task_id] = cancel_event
    loop = asyncio.get_running_loop()

    job_tuple = (
        task_id, audio_paths, course_key, model_name, dry_run,
        auto_fallback, models_order, loop, cancel_event, polish, chunk_minutes, engine
    )

    with _JOB_QUEUE_LOCK:
        is_busy = _JOB_WORKER_ACTIVE or any(
            t.get("status") in ("running", "waiting_for_vpn") for t in _BATCH_SUBMISSION_TASKS.values()
        )
        queue_pos = (len(_JOB_FIFO_QUEUE) + 1) if is_busy else 0
        initial_status = "queued" if is_busy else "running"

        _BATCH_SUBMISSION_TASKS[task_id] = {
            "task_id": task_id,
            "status": initial_status,
            "queue_position": queue_pos,
            "stage": "queued" if is_busy else "start",
            "engine": engine,
            "model": model_name,
            "course": course_key,
            "polish": polish,
            "chunk_minutes": chunk_minutes,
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
            "updated_at": time.time(),
        }

        _JOB_FIFO_QUEUE.append(job_tuple)
        if not _JOB_WORKER_ACTIVE:
            _JOB_WORKER_ACTIVE = True
            worker = threading.Thread(target=_fifo_job_worker_loop, daemon=True)
            worker.start()

    logger.info("Enqueued transcription task %s (status=%s, pos=%d)", task_id, initial_status, queue_pos)
    return {
        "status": "queued" if is_busy else "started",
        "task_id": task_id,
        "queue_position": queue_pos,
    }


@app.get("/api/batch/tasks/{task_id}", dependencies=[Depends(require_auth)])
async def get_batch_task_status(task_id: str):
    """Returns current status and log events for a batch submission task."""
    task = _BATCH_SUBMISSION_TASKS.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="شناسه عملیات ارسال یافت نشد.")
    return task


@app.get("/api/batch/active-task", dependencies=[Depends(require_auth)])
async def get_active_batch_task():
    """Returns active/recent submission task plus any FIFO-queued tasks."""
    now = time.time()
    queued = [t for t in _BATCH_SUBMISSION_TASKS.values() if t.get("status") == "queued"]
    for task in reversed(list(_BATCH_SUBMISSION_TASKS.values())):
        if task.get("status") == "running" or (now - task.get("updated_at", 0) < 60):
            return {"active_task": task, "queued_tasks": queued}
    return {"active_task": None, "queued_tasks": queued}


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
    """Fetches verbatim raw transcript, polished Markdown notes (if generated), subtitles, and log output."""
    clean_stem = Path(stem).stem
    lecture_dir = _ensure_within_dir(OUTPUT_DIR / clean_stem, OUTPUT_DIR)
    if not lecture_dir.exists():
        alt_dir = _ensure_within_dir(OUTPUT_DIR / Path(stem).name, OUTPUT_DIR)
        if alt_dir.exists():
            lecture_dir = alt_dir
            clean_stem = Path(stem).name

    raw_file = lecture_dir / f"{clean_stem}_raw.txt"
    notes_file = lecture_dir / f"{clean_stem}_notes.md"
    if not notes_file.exists():
        notes_file = lecture_dir / f"{clean_stem}_study.md"
    srt_file = lecture_dir / f"{clean_stem}.srt"
    log_file = lecture_dir / f"{clean_stem}_transcription.log"

    raw_text = raw_file.read_text(encoding="utf-8") if raw_file.exists() else ""
    polished_notes = notes_file.read_text(encoding="utf-8") if notes_file.exists() else ""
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
    course_name = "General"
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
        "has_polished_notes": bool(polished_notes),
        "raw_text": raw_text,
        "polished_notes": polished_notes,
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
    file_path = _ensure_within_dir(VOICE_DIR / safe_name, VOICE_DIR)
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
    _host = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
    try:
        _port = int(os.environ.get("PORT", "8000"))
    except ValueError:
        _port = 8000
    _ssl_cert = os.environ.get("SSL_CERTFILE", "").strip() or None
    _ssl_key = os.environ.get("SSL_KEYFILE", "").strip() or None
    _uv_kwargs: Dict[str, Any] = {"host": _host, "port": _port, "reload": True}
    if _ssl_cert and _ssl_key:
        _uv_kwargs["ssl_certfile"] = _ssl_cert
        _uv_kwargs["ssl_keyfile"] = _ssl_key
    uvicorn.run("server:app", **_uv_kwargs)
