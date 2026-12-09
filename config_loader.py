#!/usr/bin/env python3
"""
config_loader.py - Central JSON Data Loaders for Course Metadata & Prompts

Keeps course definitions, vocabularies, aliases, filename detection rules,
and prompt templates in external JSON files (`courses_config.json` and
`prompts_config.json`) rather than hardcoded in Python source files.
"""

import json
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
COURSES_CONFIG_PATH = BASE_DIR / "courses_config.json"
PROMPTS_CONFIG_PATH = BASE_DIR / "prompts_config.json"


def _load_json_file(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


def load_courses_config(path: Path = COURSES_CONFIG_PATH) -> dict[str, Any]:
    """Loads `courses_config.json` containing course definitions and lexicons."""
    return _load_json_file(path, {"version": "1.0", "courses": {}, "default_schedule_courses": []})


def load_prompts_config(path: Path = PROMPTS_CONFIG_PATH) -> dict[str, Any]:
    """Loads `prompts_config.json` containing system prompts and ASR rules."""
    return _load_json_file(path, {"version": "1.0"})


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
