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
    """Constructs the initial lexicon memory store schema."""
    base_lexicons = {
        "power": [
            "PWM", "DAB", "ZVS", "ZCS", "MOSFET", "IGBT", "Buck", "Boost", "Buck-Boost",
            "Vin", "Vout", "Vs", "Vo", "IL", "i_L(t)", "v_C(t)", "Duty Cycle D", "CCM", "DCM",
            "fs", "Ts", "ΔIL", "ΔVo", "ESR", "THD", "State-Space", "di/dt", "dv/dt"
        ],
        "machines": [
            "Park Transformation", "Clarke", "d-q axis", "lambda_d", "lambda_q", "omega_r", "omega_e",
            "theta", "v_ds", "v_qs", "i_ds", "i_qs", "Te", "L_d", "L_q", "L_m", "R_s", "R_r",
            "MMF", "EMF", "Synchronous", "Induction"
        ],
        "fem": [
            "Maxwell Equations", "div(D)=rho", "curl(E)=-dB/dt", "curl(H)=J", "Laplace", "Poisson",
            "nabla^2", "Mesh", "Shape Functions N_i", "Galerkin", "Stiffness Matrix [K]",
            "Force Vector {F}", "[K]{u}={F}", "Dirichlet", "Neumann", "Vector Potential A"
        ],
        "general": [
            "State-Space", "dx/dt = Ax + Bu", "y = Cx + Du", "Transfer Function", "Laplace",
            "Fourier", "Bode Plot", "Nyquist", "Stability", "alpha", "beta", "gamma", "omega"
        ]
    }

    # Import common phonetic corrections from transcribe.py if available
    starter_corrections = {}
    try:
        import transcribe
        if hasattr(transcribe, "COMMON_PHONETIC_CORRECTIONS"):
            for pattern, repl in transcribe.COMMON_PHONETIC_CORRECTIONS:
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
    except Exception as e:
        print(f"Note: Could not import transcribe.py ({e}). Using built-in starter corrections.")
        # Minimal built-in starter corrections
        raw_seed_pairs = [
            ("بلتاژ", "ولتاژ"), ("بوتاج", "ولتاژ"), ("گلتاج", "ولتاژ"),
            ("طوان", "توان"), ("مسرفی", "مصرفی"), ("بشارش", "دشارژ"),
            ("دیتی ساکل", "دیوتی سایکل"), ("بیسی", "دی‌سی")
        ]
        for m, c in raw_seed_pairs:
            nm = normalize_persian_text(m)
            nc = normalize_persian_text(c)
            starter_corrections[nm] = {
                "corrected": nc,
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

    for course_key in ["power", "machines", "fem", "general"]:
        memory["courses"][course_key] = {
            "base_lexicon": base_lexicons[course_key],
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

