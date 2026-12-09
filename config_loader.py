#!/usr/bin/env python3
"""
config_loader.py - Central JSON Data Loaders & Atomic Persistence for Course Metadata & Prompts

Keeps course definitions, vocabularies, aliases, filename detection rules,
and prompt templates in external JSON files (`courses_config.json` and
`prompts_config.json`) rather than hardcoded in Python source files.
"""

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
COURSES_CONFIG_PATH = BASE_DIR / "courses_config.json"
PROMPTS_CONFIG_PATH = BASE_DIR / "prompts_config.json"
LEXICON_MEMORY_PATH = BASE_DIR / "lexicon_memory.json"
COURSE_SCHEDULE_PATH = BASE_DIR / "course_schedule.json"

_COURSES_CFG_MUTEX = threading.Lock()
_LEXICON_MUTEX = threading.Lock()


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


def load_courses_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Loads `courses_config.json` containing course definitions and lexicons."""
    resolved = path if path is not None else COURSES_CONFIG_PATH
    return _load_json_file(resolved, {"version": "1.0", "courses": {}, "default_schedule_courses": []})


def load_prompts_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Loads `prompts_config.json` containing system prompts and ASR rules."""
    resolved = path if path is not None else PROMPTS_CONFIG_PATH
    return _load_json_file(resolved, {"version": "1.0"})


def sync_course_to_configs(
    course_id: str,
    title: str,
    courses_path: Optional[Path] = None,
    lexicon_path: Optional[Path] = None,
) -> None:
    """
    Non-destructively syncs a Web UI course create/update into `courses_config.json`
    and `lexicon_memory.json` under per-file locks.
    - Existing entries in `courses_config.json` preserve description, filename_keywords,
      whisper_prompt, glossary, and base_lexicon; only `title` and `aliases` membership update.
    - Existing entries in `lexicon_memory.json` are left untouched.
    """
    cid = str(course_id or "").strip().lower()
    if not cid:
        return
    clean_title = str(title or cid).strip() or cid

    resolved_courses = courses_path if courses_path is not None else COURSES_CONFIG_PATH
    resolved_lexicon = lexicon_path if lexicon_path is not None else LEXICON_MEMORY_PATH

    with _COURSES_CFG_MUTEX:
        cfg = _load_json_file(
            resolved_courses,
            {"version": "1.0", "courses": {}, "default_schedule_courses": []},
        )
        courses = cfg.setdefault("courses", {})
        if cid in courses and isinstance(courses[cid], dict):
            entry = courses[cid]
            entry["title"] = clean_title
            aliases = entry.setdefault("aliases", [])
            if isinstance(aliases, list) and cid not in [str(a).strip().lower() for a in aliases]:
                aliases.insert(0, cid)
        else:
            courses[cid] = {
                "title": clean_title,
                "description": "",
                "aliases": [cid],
                "filename_keywords": [cid],
                "whisper_prompt": "",
                "glossary": "",
                "base_lexicon": [],
            }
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
        if cid not in lex_courses:
            lex_courses[cid] = {
                "base_lexicon": [],
                "learned_corrections": {},
                "provisional_corrections": {},
            }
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
