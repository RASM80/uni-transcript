#!/usr/bin/env python3
"""
test_api_system.py - Unit and Integration Tests for the Two-Stage Lecture Transcription System
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from bootstrap_lexicon import (
    atomic_save_json,
    expand_regex_alternations,
    get_default_seed_memory,
    normalize_persian_text,
)
from api_transcribe import (
    detect_course_from_filename,
    format_timestamp_hms,
    format_timestamp_srt,
    load_lexicon_memory,
    offset_timestamps_in_text,
    parse_hms_to_seconds,
    resolve_course_key,
    update_lexicon_with_audits,
)


class TestPersianNormalization(unittest.TestCase):
    def test_arabic_yeh_and_kaf_unification(self):
        # Arabic Yeh (\u064A) -> Persian Yeh (\u06CC)
        raw_yeh = "يكسو سازي"  # with Arabic Yeh
        expected_yeh = "یکسو سازی"  # with Persian Yeh
        self.assertEqual(normalize_persian_text(raw_yeh), expected_yeh)

        # Arabic Kaf (\u0643) -> Persian Keheh (\u06A9)
        raw_kaf = "مبدل باك"
        expected_kaf = "مبدل باک"
        self.assertEqual(normalize_persian_text(raw_kaf), expected_kaf)

    def test_tatweel_and_zwnj_normalization(self):
        # Strip tatweel
        raw_tatweel = "ولــــتـاژ"
        self.assertEqual(normalize_persian_text(raw_tatweel), "ولتاژ")

        # Normalize redundant ZWNJ
        raw_zwnj = "دیوتی\u200C\u200Cسایکل"
        self.assertEqual(normalize_persian_text(raw_zwnj), "دیوتی\u200Cسایکل")

    def test_whitespace_normalization(self):
        raw_spaces = "   ولتاژ    خروجی   Vo   "
        self.assertEqual(normalize_persian_text(raw_spaces), "ولتاژ خروجی Vo")


class TestRegexAlternationExpansion(unittest.TestCase):
    def test_alternation_expansion(self):
        pattern = r"\b(بلتاژ|بوتاج|گلتاج)\b"
        expanded = expand_regex_alternations(pattern)
        self.assertEqual(expanded, ["بلتاژ", "بوتاج", "گلتاج"])

    def test_single_token_expansion(self):
        pattern = r"\bطوان\b"
        expanded = expand_regex_alternations(pattern)
        self.assertEqual(expanded, ["طوان"])


class TestLexiconMemoryFeedback(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_memory_path = Path(self.temp_dir.name) / "test_memory.json"
        seed_data = get_default_seed_memory()
        atomic_save_json(seed_data, self.temp_memory_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_candidate_promotion_threshold(self):
        # First occurrence in lecture 1 -> recorded in provisional_corrections as candidate
        audit_1 = [
            {"misheard": "گالرکینگ", "corrected": "گالرکین (Galerkin)", "type": "term"}
        ]
        count1 = update_lexicon_with_audits(self.temp_memory_path, "fem", audit_1, "lec_01")
        self.assertEqual(count1, 1)

        mem = load_lexicon_memory(self.temp_memory_path)
        fem_prov = mem["courses"]["fem"]["provisional_corrections"]
        self.assertIn("گالرکینگ", fem_prov)
        self.assertEqual(fem_prov["گالرکینگ"]["count"], 1)
        self.assertEqual(fem_prov["گالرکینگ"]["status"], "candidate")

        # Second occurrence in distinct lecture 2 -> should be promoted to learned_corrections
        audit_2 = [
            {"misheard": "گالرکینگ", "corrected": "گالرکین (Galerkin)", "type": "term"}
        ]
        count2 = update_lexicon_with_audits(self.temp_memory_path, "fem", audit_2, "lec_02")
        self.assertEqual(count2, 1)

        mem2 = load_lexicon_memory(self.temp_memory_path)
        fem_learned = mem2["courses"]["fem"]["learned_corrections"]
        fem_prov2 = mem2["courses"]["fem"]["provisional_corrections"]

        self.assertIn("گالرکینگ", fem_learned)
        self.assertEqual(fem_learned["گالرکینگ"]["count"], 2)
        self.assertEqual(fem_learned["گالرکینگ"]["status"], "active")
        self.assertNotIn("گالرکینگ", fem_prov2)

    def test_same_lecture_no_duplicate_increment(self):
        # Re-processing same lecture should update metadata without artificially boosting count
        audit = [{"misheard": "بلتاژ", "corrected": "ولتاژ", "type": "phonetic"}]
        # 'بلتاژ' is already in active learned_corrections for 'power' with count 4
        mem_before = load_lexicon_memory(self.temp_memory_path)
        c_before = mem_before["courses"]["power"]["learned_corrections"]["بلتاژ"]["count"]

        # Call with 'lec_same'
        update_lexicon_with_audits(self.temp_memory_path, "power", audit, "lec_same")
        # Call again with 'lec_same'
        update_lexicon_with_audits(self.temp_memory_path, "power", audit, "lec_same")

        mem_after = load_lexicon_memory(self.temp_memory_path)
        c_after = mem_after["courses"]["power"]["learned_corrections"]["بلتاژ"]["count"]
        # Should only increment once for distinct lecture
        self.assertEqual(c_after, c_before + 1)


class TestTimestampCalculations(unittest.TestCase):
    def test_format_timestamp_hms(self):
        self.assertEqual(format_timestamp_hms(0.0), "00:00:00")
        self.assertEqual(format_timestamp_hms(905.0), "00:15:05")
        self.assertEqual(format_timestamp_hms(3665.0), "01:01:05")

    def test_parse_hms_to_seconds(self):
        self.assertEqual(parse_hms_to_seconds("00:15:05"), 905.0)
        self.assertEqual(parse_hms_to_seconds("01:01:05"), 3665.0)

    def test_offset_timestamps_in_text(self):
        text = "### [00:02:15] مبحث اول\nاستاد شروع به تدریس کرد [00:05:30]."
        offset_text = offset_timestamps_in_text(text, 900.0)  # +15 minutes
        self.assertIn("[00:17:15]", offset_text)
        self.assertIn("[00:20:30]", offset_text)

    def test_format_timestamp_srt(self):
        self.assertEqual(format_timestamp_srt(65.5), "00:01:05,500")


class TestAtomicFileOperations(unittest.TestCase):
    def test_atomic_save_json_windows_safe(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "nested" / "test.json"
            data = {"key": "value", "unicode": "مقدار تستی"}
            atomic_save_json(data, target)
            self.assertTrue(target.exists())
            with open(target, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            self.assertEqual(loaded, data)


class TestCourseAutoDetection(unittest.TestCase):
    def test_auto_detection_keywords(self):
        self.assertEqual(detect_course_from_filename("Fem 1.m4a"), "fem")
        self.assertEqual(detect_course_from_filename("Intro fem.m4a"), "fem")
        self.assertEqual(detect_course_from_filename("Ac mag.m4a"), "machines")
        self.assertEqual(detect_course_from_filename("Dc ac magnetic circuits.m4a"), "machines")
        self.assertEqual(detect_course_from_filename("Pe 1 intro.m4a"), "power")
        self.assertEqual(detect_course_from_filename("Pe 1, s1 buck1.m4a"), "power")
        self.assertEqual(detect_course_from_filename("Statinf 1.m4a"), "statinf")
        self.assertEqual(detect_course_from_filename("استنباط آماری جلسه ۳.m4a"), "statinf")
        self.assertEqual(detect_course_from_filename("General lecture.m4a"), "general")

    def test_resolve_course_key(self):
        self.assertEqual(resolve_course_key("auto", "Fem 1.m4a"), "fem")
        self.assertEqual(resolve_course_key("a", "Ac mag.m4a"), "machines")
        self.assertEqual(resolve_course_key("p"), "power")
        self.assertEqual(resolve_course_key("fem"), "fem")
        self.assertEqual(resolve_course_key("statinf"), "statinf")
        self.assertEqual(resolve_course_key("inference"), "statinf")


class TestExternalJsonConfigLoading(unittest.TestCase):
    def test_courses_and_prompts_loaded_from_json(self):
        from config_loader import build_course_aliases, build_course_contexts, load_courses_config, load_prompts_config
        from polish_notes import build_ai_prompt

        courses_cfg = load_courses_config()
        prompts_cfg = load_prompts_config()
        self.assertIn("statinf", courses_cfg.get("courses", {}))
        self.assertTrue(prompts_cfg.get("stage_1_system_prompt"))
        self.assertTrue(prompts_cfg.get("stage_2_system_prompt"))
        self.assertIn("statinf", build_course_aliases(courses_cfg))
        self.assertIn("statinf", build_course_contexts(courses_cfg))
        rendered = build_ai_prompt("statinf", "نمونه متن آزمایشی")
        self.assertIn("استنباط آماری", rendered)
        self.assertIn("نمونه متن آزمایشی", rendered)


if __name__ == "__main__":
    unittest.main()
