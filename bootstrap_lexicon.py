#!/usr/bin/env python3
"""
bootstrap_lexicon.py - Seeds and initializes lexicon_memory.json

Migrates domain dictionaries from transcribe.py, expands regex alternations,
normalizes Persian codepoints, and initializes the two-tier memory store.
"""

import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

from config_loader import load_courses_config, load_prompts_config

# Ensure UTF-8 output on Windows
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

MEMORY_FILE_PATH = Path("lexicon_memory.json")


def normalize_persian_text(text: str) -> str:
    """
    Normalizes Persian text codepoints to prevent key collisions in dictionary lookups:
    - Unifies Arabic Yeh (\u064A) and Yeh with Hamza (\u0626) to Persian Yeh (\u06CC).
    - Unifies Arabic Kaf (\u0643) to Persian Keheh (\u06A9).
    - Strips Tatweel / Kashida (\u0640).
    - Cleans Zero-Width Non-Joiner (ZWNJ / \u200C) duplicates and whitespace boundary artifacts.
    - Standardizes repeated whitespaces and applies standard NFC normalization.
    """
    if not text:
        return ""

    # Normalize unicode to NFC first
    text = unicodedata.normalize("NFC", text)

    # 1. Arabic Yeh variants -> Persian Yeh
    text = text.replace("\u064A", "\u06CC")  # ي -> ی
    text = text.replace("\u0649", "\u06CC")  # ى -> ی
    text = text.replace("\u0626", "\u06CC")  # ئ -> ی

    # 2. Arabic Kaf -> Persian Keheh
    text = text.replace("\u0643", "\u06A9")  # ك -> ک

    # 3. Strip Tatweel
    text = text.replace("\u0640", "")  # ـ

    # 4. Standardize ZWNJ (\u200C)
    text = re.sub(r"\u200C{2,}", "\u200C", text)
    # Remove ZWNJ at word boundaries
    text = re.sub(r"(^\u200C+|\u200C+$)", "", text)
    text = re.sub(r"\s+\u200C+|\u200C+\s+", " ", text)

    # 5. Clean redundant spaces
    text = re.sub(r"[ \t]+", " ", text).strip()
    return unicodedata.normalize("NFC", text)


def expand_regex_alternations(pattern_str: str) -> list[str]:
    """
    Extracts literal words from regex alternation groups like:
    r"\b(بلتاژ|بوتاج|گلتاج)\b" -> ["بلتاژ", "بوتاج", "گلتاج"]
    r"\bطوان\b" -> ["طوان"]
    """
    # Strip word boundaries and lookaheads
    cleaned = re.sub(r"\\b", "", pattern_str)
    cleaned = re.sub(r"\(\?[^)]+\)", "", cleaned)
    cleaned = cleaned.strip()

    # Extract alternation within parentheses
    match = re.search(r"\(([^)]+)\)", cleaned)
    if match:
        options = match.group(1).split("|")
        return [normalize_persian_text(opt.strip()) for opt in options if opt.strip()]

    # Otherwise treat as literal token
    cleaned = normalize_persian_text(cleaned)
    return [cleaned] if cleaned else []


def atomic_save_json(data: dict, target_path: Path):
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

    # Explicitly close before rename (prevents WinError 32 on Windows)
    try:
        os.replace(temp_path, target_path)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise


def get_default_seed_memory() -> dict:
    """Constructs the initial lexicon memory store schema from external JSON config files."""
    courses_cfg = load_courses_config()
    prompts_cfg = load_prompts_config()

    starter_corrections = {}
    for pattern, repl in prompts_cfg.get("whisper_phonetic_corrections", []):
        normalized_repl = normalize_persian_text(repl)
        for misheard_word in expand_regex_alternations(pattern):
            if misheard_word and misheard_word != normalized_repl:
                starter_corrections[misheard_word] = {
                    "corrected": normalized_repl,
                    "type": "phonetic",
                    "count": 4,
                    "status": "active",
                    "last_seen": "2026-11-05",
                    "lectures": ["bootstrap_seed"]
                }

    memory = {
        "version": "1.1.0",
        "description": "Closed-loop course lexicon and phonetic error correction store",
        "courses": {}
    }

    for course_key, meta in courses_cfg.get("courses", {}).items():
        memory["courses"][course_key] = {
            "base_lexicon": list(meta.get("base_lexicon", [])),
            "learned_corrections": dict(starter_corrections) if course_key == "power" else {},
            "provisional_corrections": {}
        }

    return memory


def bootstrap():
    print("Bootstrapping lexicon_memory.json...")
    memory_data = get_default_seed_memory()
    atomic_save_json(memory_data, MEMORY_FILE_PATH)
    active_count = len(memory_data["courses"]["power"]["learned_corrections"])
    print(f"Success! Initialized {MEMORY_FILE_PATH} (Version {memory_data['version']}).")
    print(f"Loaded {active_count} starter active corrections for course 'power'.")
    print(f"Courses registered: {list(memory_data['courses'].keys())}")


if __name__ == "__main__":
    bootstrap()

