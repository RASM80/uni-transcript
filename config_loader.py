#!/usr/bin/env python3
"""
config_loader.py - Central DATA_DIR Storage, .env Loading, Template Seeding & Atomic Persistence

Manages all mutable runtime JSON stores inside DATA_DIR (default: ./data):
- app_config.json (language, calendar, timezone, Geo-Guard, API key, engine defaults, setup state)
- courses_config.json (course descriptions, languages, aliases, keywords, glossaries, prompts)
- prompts_config.json (global Stage 1, Stage 2, Polish prompts & presets)
- models_config.json (editable Gemini + Local Whisper model catalog)
- lexicon_memory.json (closed-loop course lexicon & phonetic corrections)
- course_schedule.json (semester dates, courses, slots, custom sessions, audio links)

Automatically migrates legacy root-level JSON files into DATA_DIR on first run,
or seeds clean English/Gregorian defaults from templates/*.example.json on fresh clones.
"""

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env", override=False)
except Exception:
    pass


def _resolve_dir(env_var: str, default_path: Path) -> Path:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return default_path
    p = Path(raw)
    return p if p.is_absolute() else (BASE_DIR / p)


DATA_DIR = _resolve_dir("DATA_DIR", BASE_DIR / "data")
TEMPLATES_DIR = BASE_DIR / "templates"
VOICE_DIR = _resolve_dir("VOICE_DIR", BASE_DIR / "Voice")
OUTPUT_DIR = _resolve_dir("OUTPUT_DIR", BASE_DIR / "output")
TRASH_DIR = DATA_DIR / ".trash"

APP_CONFIG_PATH = DATA_DIR / "app_config.json"
COURSES_CONFIG_PATH = DATA_DIR / "courses_config.json"
PROMPTS_CONFIG_PATH = DATA_DIR / "prompts_config.json"
MODELS_CONFIG_PATH = DATA_DIR / "models_config.json"
LEXICON_MEMORY_PATH = DATA_DIR / "lexicon_memory.json"
COURSE_SCHEDULE_PATH = DATA_DIR / "course_schedule.json"
AUTH_FILE_PATH = DATA_DIR / ".web_auth.json"
SESSIONS_FILE_PATH = DATA_DIR / ".web_sessions.json"
USER_SETTINGS_PATH = DATA_DIR / ".user_settings.json"
BATCH_REGISTRY_PATH = DATA_DIR / ".batch_registry.json"
BATCH_MANIFEST_PATH = DATA_DIR / ".batch_manifest.json"

_APP_CFG_MUTEX = threading.Lock()
_COURSES_CFG_MUTEX = threading.Lock()
_PROMPTS_CFG_MUTEX = threading.Lock()
_MODELS_CFG_MUTEX = threading.Lock()
_LEXICON_MUTEX = threading.Lock()
_INIT_MUTEX = threading.Lock()

DEFAULT_APP_CONFIG: dict[str, Any] = {
    "version": "2.0",
    "setup_completed": False,
    "ui_language": "en",
    "calendar_system": "gregorian",
    "week_start_day": "mon",
    "timezone": "UTC",
    "geo_guard_enabled": False,
    "geo_guard_blocked_countries": ["IR"],
    "default_engine": "gemini",
    "default_model": "gemini-2.5-flash",
    "default_whisper_model": "large-v3-turbo",
    "default_polish": False,
    "chunk_minutes": 15,
    "audio_preprocess": True,
    "gemini_api_key": "",
}


def _env_bool(name: str, default: Optional[bool] = None) -> Optional[bool]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def atomic_save_json(data: dict, target_path: Path) -> None:
    """
    Writes JSON data atomically with Windows-safe file handling:
    Closes the temporary file handle prior to calling os.replace.
    """
    target_path = Path(target_path)
    parent_dir = target_path.parent
    parent_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile("w", dir=parent_dir, delete=False, encoding="utf-8") as tf:
        json.dump(data, tf, ensure_ascii=False, indent=2)
        temp_path = Path(tf.name)

    try:
        os.replace(temp_path, target_path)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise


def _load_json_file(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


def _copy_if_missing(dest: Path, legacy_src: Optional[Path], template_src: Optional[Path]) -> str:
    """
    Ensures `dest` exists by migrating `legacy_src` first or seeding from `template_src`.
    Returns: 'exists' | 'migrated' | 'seeded' | 'missing'
    """
    if dest.exists():
        return "exists"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if legacy_src is not None and legacy_src.exists() and legacy_src.resolve() != dest.resolve():
        shutil.copy2(legacy_src, dest)
        return "migrated"
    if template_src is not None and template_src.exists():
        shutil.copy2(template_src, dest)
        return "seeded"
    return "missing"


def ensure_data_dir_initialized(
    data_dir: Optional[Path] = None,
    legacy_root: Optional[Path] = None,
    templates_dir: Optional[Path] = None,
) -> dict[str, str]:
    """
    Idempotently initializes `data_dir` by migrating legacy root JSON files when present
    or seeding clean open-source defaults from `templates/*.example.json`.
    """
    d_dir = Path(data_dir) if data_dir is not None else DATA_DIR
    l_root = Path(legacy_root) if legacy_root is not None else BASE_DIR
    t_dir = Path(templates_dir) if templates_dir is not None else TEMPLATES_DIR

    with _INIT_MUTEX:
        d_dir.mkdir(parents=True, exist_ok=True)
        statuses: dict[str, str] = {}

        mappings = [
            ("courses_config.json", "courses_config.json", "courses_config.example.json"),
            ("course_schedule.json", "course_schedule.json", "course_schedule.example.json"),
            ("prompts_config.json", "prompts_config.json", "prompts_config.example.json"),
            ("models_config.json", "models_config.json", "models_config.example.json"),
            ("lexicon_memory.json", "lexicon_memory.json", "lexicon_memory.example.json"),
            (".web_auth.json", ".web_auth.json", None),
            (".user_settings.json", ".user_settings.json", None),
            (".batch_registry.json", ".batch_registry.json", None),
            (".batch_manifest.json", ".batch_manifest.json", None),
        ]

        migrated_legacy_core = False
        for target_name, legacy_name, template_name in mappings:
            dest = d_dir / target_name
            legacy_src = (l_root / legacy_name) if legacy_name else None
            template_src = (t_dir / template_name) if template_name else None
            st = _copy_if_missing(dest, legacy_src, template_src)
            statuses[target_name] = st
            if st == "migrated" and target_name in ("courses_config.json", "course_schedule.json"):
                migrated_legacy_core = True

        app_cfg_dest = d_dir / "app_config.json"
        if not app_cfg_dest.exists():
            seed = dict(DEFAULT_APP_CONFIG)
            if migrated_legacy_core:
                # Preserve existing local Persian/Jalali/Geo-Guard environment seamlessly
                seed.update({
                    "setup_completed": True,
                    "ui_language": "fa",
                    "calendar_system": "jalali",
                    "week_start_day": "sat",
                    "timezone": "Asia/Tehran",
                    "geo_guard_enabled": True,
                    "geo_guard_blocked_countries": ["IR"],
                })
                # Also ensure migrated schedule carries calendar metadata without breaking old fields
                sched_dest = d_dir / "course_schedule.json"
                if sched_dest.exists():
                    sched_data = _load_json_file(sched_dest, {})
                    sem = sched_data.setdefault("semester", {})
                    if isinstance(sem, dict):
                        sem.setdefault("calendar_system", "jalali")
                        sem.setdefault("week_start_day", "sat")
                        sem.setdefault("timezone", "Asia/Tehran")
                        atomic_save_json(sched_data, sched_dest)
            else:
                env_geo = _env_bool("GEO_GUARD_ENABLED", None)
                if env_geo is not None:
                    seed["geo_guard_enabled"] = env_geo
                env_countries = os.environ.get("GEO_GUARD_BLOCKED_COUNTRIES", "").strip()
                if env_countries:
                    seed["geo_guard_blocked_countries"] = [
                        c.strip().upper() for c in env_countries.split(",") if c.strip()
                    ]
            atomic_save_json(seed, app_cfg_dest)
            statuses["app_config.json"] = "migrated_seed" if migrated_legacy_core else "seeded"
        else:
            statuses["app_config.json"] = "exists"

        return statuses


# Initialize DATA_DIR once at import time (safe, idempotent)
ensure_data_dir_initialized()


def load_app_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Loads `app_config.json` merged with defaults and environment overrides."""
    resolved = path if path is not None else APP_CONFIG_PATH
    with _APP_CFG_MUTEX:
        raw = _load_json_file(resolved, DEFAULT_APP_CONFIG)
        cfg = dict(DEFAULT_APP_CONFIG)
        cfg.update(raw)
        return cfg


def save_app_config(updates: dict[str, Any], path: Optional[Path] = None) -> dict[str, Any]:
    """Atomically merges and persists updates into `app_config.json`."""
    resolved = path if path is not None else APP_CONFIG_PATH
    with _APP_CFG_MUTEX:
        cfg = dict(DEFAULT_APP_CONFIG)
        cfg.update(_load_json_file(resolved, DEFAULT_APP_CONFIG))
        if isinstance(updates, dict):
            for k, v in updates.items():
                if k == "gemini_api_key":
                    # Only overwrite stored key if a non-masked value or explicit clear is sent
                    if v is None:
                        continue
                    s_val = str(v).strip()
                    if s_val == "__KEEP__" or ("..." in s_val and len(s_val) < 20):
                        continue
                    cfg[k] = s_val
                else:
                    cfg[k] = v
        atomic_save_json(cfg, resolved)
        return cfg


def get_gemini_api_key(explicit_key: Optional[str] = None, path: Optional[Path] = None) -> str:
    """Resolves the active Gemini API key: explicit arg -> app_config.json -> GEMINI_API_KEY env."""
    if explicit_key and str(explicit_key).strip():
        return str(explicit_key).strip()
    cfg = load_app_config(path=path)
    stored = str(cfg.get("gemini_api_key", "") or "").strip()
    if stored:
        return stored
    return str(os.environ.get("GEMINI_API_KEY", "") or "").strip()


def mask_secret(secret: str) -> str:
    """Returns a non-reversible masked representation of an API key for UI display."""
    s = str(secret or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "•" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def get_public_app_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Returns app_config safe for API responses (never returns raw API keys)."""
    cfg = load_app_config(path=path)
    resolved_key = get_gemini_api_key(path=path)
    out = dict(cfg)
    out.pop("gemini_api_key", None)
    out["has_gemini_api_key"] = bool(resolved_key)
    out["gemini_api_key_masked"] = mask_secret(resolved_key)
    out["gemini_api_key_source"] = (
        "app_config" if str(cfg.get("gemini_api_key", "")).strip()
        else ("env" if str(os.environ.get("GEMINI_API_KEY", "")).strip() else "none")
    )
    return out


def load_courses_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Loads `courses_config.json` containing course definitions and lexicons."""
    resolved = path if path is not None else COURSES_CONFIG_PATH
    return _load_json_file(resolved, {"version": "2.0", "courses": {}, "default_schedule_courses": []})


def load_prompts_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Loads `prompts_config.json` containing system prompts, presets, and ASR rules."""
    resolved = path if path is not None else PROMPTS_CONFIG_PATH
    data = _load_json_file(resolved, {"version": "2.0"})
    # Ensure presets dictionary is always available from template if missing in migrated config
    if "presets" not in data or not isinstance(data.get("presets"), dict):
        tpl = _load_json_file(TEMPLATES_DIR / "prompts_config.example.json", {})
        if isinstance(tpl.get("presets"), dict):
            data["presets"] = tpl["presets"]
    return data


def save_prompts_config(updates: dict[str, Any], path: Optional[Path] = None) -> dict[str, Any]:
    """Atomically updates `prompts_config.json`."""
    resolved = path if path is not None else PROMPTS_CONFIG_PATH
    with _PROMPTS_CFG_MUTEX:
        current = load_prompts_config(path=resolved)
        allowed = {
            "active_preset",
            "stage_1_system_prompt",
            "stage_2_system_prompt",
            "polish_notes_prompt_template",
            "whisper_whitelist_doubles",
            "whisper_phonetic_corrections",
        }
        for k, v in (updates or {}).items():
            if k in allowed:
                current[k] = v
        atomic_save_json(current, resolved)
        return current


def reset_prompts_config(preset_id: Optional[str] = None, path: Optional[Path] = None) -> dict[str, Any]:
    """Resets `prompts_config.json` to the clean template or applies a named preset."""
    resolved = path if path is not None else PROMPTS_CONFIG_PATH
    tpl = _load_json_file(TEMPLATES_DIR / "prompts_config.example.json", {"version": "2.0"})
    with _PROMPTS_CFG_MUTEX:
        current = load_prompts_config(path=resolved)
        presets = tpl.get("presets", {}) if isinstance(tpl.get("presets"), dict) else {}
        if preset_id and preset_id in presets:
            p = presets[preset_id]
            current["active_preset"] = preset_id
            if p.get("stage_1_system_prompt"):
                current["stage_1_system_prompt"] = p["stage_1_system_prompt"]
            if p.get("stage_2_system_prompt"):
                current["stage_2_system_prompt"] = p["stage_2_system_prompt"]
            current["presets"] = presets
            atomic_save_json(current, resolved)
            return current
        atomic_save_json(tpl, resolved)
        return tpl


def load_models_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Loads editable Gemini & Local Whisper model catalog from `models_config.json`."""
    resolved = path if path is not None else MODELS_CONFIG_PATH
    fallback = _load_json_file(
        TEMPLATES_DIR / "models_config.example.json",
        {"version": "1.0", "default_model": "gemini-2.5-flash", "models": [], "whisper_models": []},
    )
    data = _load_json_file(resolved, fallback)
    if not data.get("models"):
        data["models"] = list(fallback.get("models", []))
    if "whisper_models" not in data:
        data["whisper_models"] = list(fallback.get("whisper_models", []))
    if not data.get("default_model") and data["models"]:
        data["default_model"] = data["models"][0]["id"]
    return data


def save_models_config(new_config: dict[str, Any], path: Optional[Path] = None) -> dict[str, Any]:
    """Atomically persists updated model catalog to `models_config.json`."""
    resolved = path if path is not None else MODELS_CONFIG_PATH
    with _MODELS_CFG_MUTEX:
        current = load_models_config(path=resolved)
        if "models" in new_config and isinstance(new_config["models"], list):
            cleaned_models = []
            for idx, m in enumerate(new_config["models"], 1):
                if not isinstance(m, dict) or not str(m.get("id", "")).strip():
                    continue
                mid = str(m["id"]).strip()
                cleaned_models.append({
                    "id": mid,
                    "name": str(m.get("name") or mid).strip(),
                    "provider": str(m.get("provider") or "gemini").strip(),
                    "tier": str(m.get("tier") or "standard").strip(),
                    "badge": str(m.get("badge") or "").strip(),
                    "desc": str(m.get("desc") or "").strip(),
                    "rank": int(m.get("rank", idx)),
                    "rpm": int(m.get("rpm", 10)),
                    "tpm": int(m.get("tpm", 250000)),
                    "rpd": int(m.get("rpd", 500)),
                    "enabled": bool(m.get("enabled", True)),
                })
            if not cleaned_models:
                raise ValueError("At least one model must be configured.")
            current["models"] = cleaned_models
        if "whisper_models" in new_config and isinstance(new_config["whisper_models"], list):
            current["whisper_models"] = new_config["whisper_models"]
        if "default_model" in new_config and str(new_config["default_model"]).strip():
            current["default_model"] = str(new_config["default_model"]).strip()
        elif current["models"]:
            enabled = [m for m in current["models"] if m.get("enabled", True)]
            current["default_model"] = (enabled[0] if enabled else current["models"][0])["id"]
        atomic_save_json(current, resolved)
        return current


def reset_models_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Resets `models_config.json` back to `templates/models_config.example.json`."""
    resolved = path if path is not None else MODELS_CONFIG_PATH
    tpl = _load_json_file(
        TEMPLATES_DIR / "models_config.example.json",
        {"version": "1.0", "default_model": "gemini-2.5-flash", "models": [], "whisper_models": []},
    )
    with _MODELS_CFG_MUTEX:
        atomic_save_json(tpl, resolved)
        return tpl


def _normalize_str_list(val: Any) -> list[str]:
    if isinstance(val, str):
        items = [x.strip() for x in val.replace("\n", ",").split(",")]
    elif isinstance(val, list):
        items = [str(x).strip() for x in val]
    else:
        return []
    seen = set()
    out = []
    for item in items:
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out


def sync_course_to_configs(
    course_id: str,
    title: str,
    courses_path: Optional[Path] = None,
    lexicon_path: Optional[Path] = None,
    extra_fields: Optional[dict[str, Any]] = None,
) -> None:
    """
    Non-destructively syncs a Web UI course create/update into `courses_config.json`
    and `lexicon_memory.json` under per-file locks.
    - When `extra_fields` is omitted, existing rich fields (description, keywords, glossary,
      base_lexicon, custom prompts) are preserved untouched; only `title` and `aliases` update.
    - When `extra_fields` explicitly includes rich AI fields, they are updated cleanly.
    """
    cid = str(course_id or "").strip().lower()
    if not cid:
        return
    clean_title = str(title or cid).strip() or cid
    extra = extra_fields if isinstance(extra_fields, dict) else {}

    resolved_courses = courses_path if courses_path is not None else COURSES_CONFIG_PATH
    resolved_lexicon = lexicon_path if lexicon_path is not None else LEXICON_MEMORY_PATH

    new_base_lexicon: Optional[list[str]] = None

    with _COURSES_CFG_MUTEX:
        cfg = _load_json_file(
            resolved_courses,
            {"version": "2.0", "courses": {}, "default_schedule_courses": []},
        )
        courses = cfg.setdefault("courses", {})
        if cid in courses and isinstance(courses[cid], dict):
            entry = courses[cid]
            entry["title"] = clean_title
            aliases = entry.setdefault("aliases", [])
            if isinstance(aliases, list) and cid not in [str(a).strip().lower() for a in aliases]:
                aliases.insert(0, cid)
        else:
            default_lang = load_app_config().get("ui_language", "en")
            entry = {
                "title": clean_title,
                "description": "",
                "language": default_lang,
                "aliases": [cid],
                "filename_keywords": [cid],
                "whisper_prompt": "",
                "glossary": "",
                "base_lexicon": [],
                "custom_stage1_prompt": "",
                "custom_stage2_prompt": "",
            }
            courses[cid] = entry

        # Apply any explicitly supplied rich AI metadata fields
        for str_field in ("description", "language", "whisper_prompt", "glossary", "custom_stage1_prompt", "custom_stage2_prompt"):
            if str_field in extra and extra[str_field] is not None:
                entry[str_field] = str(extra[str_field]).strip()
        if "aliases" in extra and extra["aliases"] is not None:
            parsed_aliases = _normalize_str_list(extra["aliases"])
            if cid not in [a.lower() for a in parsed_aliases]:
                parsed_aliases.insert(0, cid)
            entry["aliases"] = parsed_aliases
        if "filename_keywords" in extra and extra["filename_keywords"] is not None:
            entry["filename_keywords"] = _normalize_str_list(extra["filename_keywords"])
        if "base_lexicon" in extra and extra["base_lexicon"] is not None:
            new_base_lexicon = _normalize_str_list(extra["base_lexicon"])
            entry["base_lexicon"] = new_base_lexicon

        atomic_save_json(cfg, resolved_courses)

    with _LEXICON_MUTEX:
        lex = _load_json_file(
            resolved_lexicon,
            {
                "version": "1.1.0",
                "description": "Closed-loop course lexicon and phonetic error correction store",
                "courses": {},
            },
        )
        lex_courses = lex.setdefault("courses", {})
        changed = False
        if cid not in lex_courses:
            lex_courses[cid] = {
                "base_lexicon": list(new_base_lexicon) if new_base_lexicon is not None else [],
                "learned_corrections": {},
                "provisional_corrections": {},
            }
            changed = True
        elif new_base_lexicon is not None:
            lex_courses[cid]["base_lexicon"] = list(new_base_lexicon)
            changed = True
        if changed:
            atomic_save_json(lex, resolved_lexicon)


def build_course_aliases(courses_cfg: dict[str, Any] | None = None) -> dict[str, str]:
    """Builds alias -> canonical course_id mapping from courses_config.json."""
    cfg = courses_cfg if courses_cfg is not None else load_courses_config()
    aliases: dict[str, str] = {"auto": "auto", "a": "auto"}
    for course_id, meta in cfg.get("courses", {}).items():
        cid = str(course_id).strip().lower()
        if not cid:
            continue
        aliases[cid] = cid
        for alias in meta.get("aliases", []):
            cleaned = str(alias).strip().lower()
            if cleaned:
                aliases[cleaned] = cid
    return aliases


def get_course_ids(courses_cfg: dict[str, Any] | None = None) -> list[str]:
    """Returns configured course IDs in declaration order."""
    cfg = courses_cfg if courses_cfg is not None else load_courses_config()
    ids = [str(cid) for cid in cfg.get("courses", {}).keys()]
    return ids if ids else ["general"]


def build_course_contexts(courses_cfg: dict[str, Any] | None = None) -> dict[str, dict[str, str]]:
    """Builds {course_id: {'title': ..., 'glossary': ...}} for polish_notes.py."""
    cfg = courses_cfg if courses_cfg is not None else load_courses_config()
    contexts: dict[str, dict[str, str]] = {}
    for cid, meta in cfg.get("courses", {}).items():
        contexts[cid] = {
            "title": str(meta.get("title", cid)),
            "glossary": str(meta.get("glossary", "")),
        }
    if "general" not in contexts:
        contexts["general"] = {"title": "General", "glossary": ""}
    return contexts


def build_whisper_prompts(courses_cfg: dict[str, Any] | None = None) -> dict[str, str]:
    """Builds {course_id: whisper_prompt} for transcribe.py."""
    cfg = courses_cfg if courses_cfg is not None else load_courses_config()
    prompts: dict[str, str] = {}
    for cid, meta in cfg.get("courses", {}).items():
        prompts[cid] = str(meta.get("whisper_prompt", ""))
    return prompts
