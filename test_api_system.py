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


class TestCourseConfigSyncAndDynamicResolution(unittest.TestCase):
    def test_sync_non_destructive_and_dynamic_resolution(self):
        from unittest.mock import patch
        import config_loader
        import course_schedule

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            courses_path = tmp / "courses_config.json"
            lexicon_path = tmp / "lexicon_memory.json"
            schedule_path = tmp / "course_schedule.json"

            # Seed existing course with curated prompt & glossary
            atomic_save_json({
                "version": "1.0",
                "courses": {
                    "power": {
                        "title": "الکترونیک قدرت ۱",
                        "description": "curated",
                        "aliases": ["power", "p"],
                        "filename_keywords": ["pe"],
                        "whisper_prompt": "KEEP_PROMPT",
                        "glossary": "KEEP_GLOSSARY",
                        "base_lexicon": ["PWM"]
                    }
                },
                "default_schedule_courses": []
            }, courses_path)
            atomic_save_json({
                "version": "1.1.0",
                "courses": {
                    "power": {
                        "base_lexicon": ["PWM"],
                        "learned_corrections": {"بلتاژ": {"corrected": "ولتاژ", "count": 4}},
                        "provisional_corrections": {}
                    }
                }
            }, lexicon_path)

            with patch.object(config_loader, "COURSES_CONFIG_PATH", courses_path), \
                 patch.object(config_loader, "LEXICON_MEMORY_PATH", lexicon_path), \
                 patch.object(course_schedule, "SCHEDULE_FILE_PATH", schedule_path):
                # 1. New course syncs into both JSONs and resolves dynamically without module reload
                config_loader.sync_course_to_configs("signal_proc", "پردازش سیگنال")
                self.assertEqual(resolve_course_key("signal_proc"), "signal_proc")

                cfg = config_loader.load_courses_config()
                self.assertIn("signal_proc", cfg["courses"])
                self.assertEqual(cfg["courses"]["signal_proc"]["filename_keywords"], ["signal_proc"])

                lex = load_lexicon_memory()
                self.assertIn("signal_proc", lex["courses"])

                # 2. Existing course PUT updates title non-destructively
                config_loader.sync_course_to_configs("power", "الکترونیک قدرت پیشرفته")
                cfg2 = config_loader.load_courses_config()
                self.assertEqual(cfg2["courses"]["power"]["title"], "الکترونیک قدرت پیشرفته")
                self.assertEqual(cfg2["courses"]["power"]["whisper_prompt"], "KEEP_PROMPT")
                self.assertEqual(cfg2["courses"]["power"]["glossary"], "KEEP_GLOSSARY")
                self.assertEqual(cfg2["courses"]["power"]["filename_keywords"], ["pe"])

                lex2 = load_lexicon_memory()
                self.assertIn("بلتاژ", lex2["courses"]["power"]["learned_corrections"])

                # 3. Missing schedule file -> find_linked_course_for_audio is read-only (does NOT create file)
                self.assertIsNone(course_schedule.find_linked_course_for_audio("Voice 261115_104445.m4a"))
                self.assertFalse(schedule_path.exists())

                # 4. Linked session audio takes precedence under course="auto" (case-insensitive)
                atomic_save_json({
                    "version": "1.0",
                    "courses": [],
                    "session_overrides": {},
                    "session_audio_links": {
                        "signal_proc:1405-08-24": ["Voice 261115_104445.m4a"]
                    }
                }, schedule_path)
                self.assertEqual(resolve_course_key("auto", "voice 261115_104445.m4a"), "signal_proc")


class TestPerFileStickyModelFallback(unittest.TestCase):
    def setUp(self):
        import api_transcribe
        api_transcribe.clear_exhausted_models()

    def tearDown(self):
        import api_transcribe
        api_transcribe.clear_exhausted_models()

    def test_forward_tail_and_single_attempt_wrap_back_and_429_skip(self):
        from unittest.mock import MagicMock, patch
        import api_transcribe

        # Pool: [m0, m1, m2]. Start at cursor=1 (m1).
        # m1 & m2 fail -> wrap back to m0 with single attempt (max_retries=1) -> m0 succeeds!
        calls = []

        def fake_gen(model, contents):
            calls.append(model)
            if model in ("m1", "m2"):
                raise RuntimeError("504 DEADLINE_EXCEEDED")
            resp = MagicMock()
            resp.text = "متن کامل پیاده‌سازی شده با موفقیت برای تست رپ بک."
            return resp

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = fake_gen

        with patch("api_transcribe.time.sleep"):
            text, used = api_transcribe.call_gemini_with_fallback(
                client=mock_client,
                contents=["p"],
                primary_model="m0",
                candidate_pool=["m0", "m1", "m2"],
                stage_name="TestWrap",
                max_retries=3,
                start_index=1,
            )

        self.assertEqual(used, "m0")
        self.assertEqual(calls, ["m1", "m2", "m0"])

        # Verify wrap-back uses strictly 1 attempt even on 503 transient error
        calls2 = []

        def fake_gen_all_503(model, contents):
            calls2.append(model)
            raise RuntimeError("503 UNAVAILABLE")

        mock_client.models.generate_content.side_effect = fake_gen_all_503
        with patch("api_transcribe.time.sleep"):
            with self.assertRaises(RuntimeError):
                api_transcribe.call_gemini_with_fallback(
                    client=mock_client,
                    contents=["p"],
                    primary_model="m0",
                    candidate_pool=["m0", "m1"],
                    stage_name="TestWrapSingleAttempt",
                    max_retries=3,
                    start_index=1,
                )
        # m1 gets 3 retries, wrapped-back m0 gets strictly 1 attempt
        self.assertEqual(calls2, ["m1", "m1", "m1", "m0"])

        # Verify 429 daily-exhausted model is NEVER called (no legacy + exhausted_models)
        api_transcribe.mark_model_exhausted("m0")
        api_transcribe.mark_model_exhausted("m1")
        calls3 = []
        mock_client.models.generate_content.side_effect = lambda model, contents: calls3.append(model)
        with self.assertRaises(api_transcribe.DailyQuotaExhaustedException):
            api_transcribe.call_gemini_with_fallback(
                client=mock_client,
                contents=["p"],
                primary_model="m0",
                candidate_pool=["m0", "m1"],
                stage_name="TestAllExhausted",
            )
        self.assertEqual(calls3, [])

    def test_date_rollover_clears_exhausted_models(self):
        import api_transcribe
        api_transcribe.mark_model_exhausted("gemini-3.8-flash")
        self.assertTrue(api_transcribe.is_model_exhausted("gemini-3.8-flash"))
        # Simulate previous day timestamp
        api_transcribe._EXHAUSTED_DAILY_DATE = "2000-01-01"
        self.assertFalse(api_transcribe.is_model_exhausted("gemini-3.8-flash"))

    def test_direct_pipeline_sticky_per_file_reset_and_no_scratch_poisoning(self):
        from unittest.mock import MagicMock, patch
        import api_transcribe

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f_a = tmp / "file_a.m4a"
            f_b = tmp / "file_b.m4a"
            f_a.write_bytes(b"a")
            f_b.write_bytes(b"b")
            out_dir = tmp / "out"
            reg_file = tmp / "reg.json"

            def fake_stage0(audio_path, scratch_dir, seg, logger=None):
                scratch_dir.mkdir(parents=True, exist_ok=True)
                c0 = scratch_dir / "chunk_000.m4a"
                c1 = scratch_dir / "chunk_001.m4a"
                c0.write_bytes(b"0")
                c1.write_bytes(b"1")
                return [(c0, 10.0), (c1, 10.0)]

            call_log = []
            # File A chk0: m0 fails -> m1 succeeds (cursor=1)
            # File A chk1: starts directly at m1 (m0 NOT called!) -> m1 succeeds
            # File B chk0: cursor resets to 0 -> starts at m0 -> m0 succeeds!
            # File B chk1: ALL models fail -> should emit chunk_failed, NOT write .scratch, NOT count succeeded
            chunk_counter = {"n": 0}

            def fake_generate(model, contents):
                call_log.append((chunk_counter["n"], model))
                if chunk_counter["n"] == 0 and model == "m0":
                    raise RuntimeError("504 DEADLINE_EXCEEDED")
                if chunk_counter["n"] == 3:
                    raise RuntimeError("504 DEADLINE_EXCEEDED")
                resp = MagicMock()
                resp.text = "[00:00:00] متن تست موفق با طول کافی برای اعتبارسنجی خروجی."
                return resp

            orig_call = api_transcribe.call_gemini_with_fallback

            def counting_call(*args, **kwargs):
                try:
                    return orig_call(*args, **kwargs)
                finally:
                    chunk_counter["n"] += 1

            mock_client = MagicMock()
            mock_client.models.generate_content.side_effect = fake_generate
            events = []

            with patch("api_transcribe.verify_outbound_ip", return_value={"country": "GB"}), \
                 patch("api_transcribe.get_genai_client", return_value=mock_client), \
                 patch("api_transcribe.run_stage0_audio_conditioning", side_effect=fake_stage0), \
                 patch("api_transcribe.upload_with_ttl_manifest", return_value=MagicMock()), \
                 patch("api_transcribe.BATCH_REGISTRY_FILE", reg_file), \
                 patch("api_transcribe.time.sleep"), \
                 patch("api_transcribe.call_gemini_with_fallback", side_effect=counting_call):
                res = api_transcribe.submit_direct_pipeline(
                    audio_files=[f_a, f_b],
                    course_key="general",
                    model_name="m0",
                    output_root=str(out_dir),
                    dry_run=False,
                    auto_fallback=True,
                    candidate_models=["m0", "m1"],
                    progress_callback=events.append,
                    resume=False,
                )

            # File A chk0 tried m0 then m1; File A chk1 started directly at m1 (no m0!)
            chk0_models = [m for n, m in call_log if n == 0]
            chk1_models = [m for n, m in call_log if n == 1]
            chk2_models = [m for n, m in call_log if n == 2]
            self.assertEqual(chk0_models, ["m0", "m1"])
            self.assertEqual(chk1_models, ["m1"])
            # File B chk0 reset cursor to 0 -> started at m0!
            self.assertEqual(chk2_models, ["m0"])

            # Failed File B chk1: succeeded_chunks=3, failed_chunks=1, no .scratch raw file written
            self.assertEqual(res["succeeded_chunks"], 3)
            self.assertEqual(res["failed_chunks"], 1)
            self.assertTrue(any(e.get("stage") == "chunk_failed" for e in events))
            self.assertFalse((out_dir / "file_b" / ".scratch" / "chunk_001_raw.txt").exists())

    def test_cli_process_single_audio_sticky_stage1_and_stage2_and_cached(self):
        from unittest.mock import MagicMock, patch
        import api_transcribe

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            audio = tmp / "lec.m4a"
            audio.write_bytes(b"a")
            out_dir = tmp / "out"

            def fake_stage0(audio_path, scratch_dir, seg, logger=None):
                scratch_dir.mkdir(parents=True, exist_ok=True)
                chunks = []
                for i in range(3):
                    p = scratch_dir / f"chunk_{i:03d}.m4a"
                    p.write_bytes(b"x")
                    chunks.append((p, 10.0))
                # Pre-populate chunk 1 raw cache to test resume=True does not break cursor
                (scratch_dir / "chunk_001_raw.txt").write_text("[00:00:00] cached raw chunk text for test", encoding="utf-8")
                return chunks

            s1_indices = []
            s2_indices = []

            def fake_s1(chunk_path, course_key, memory_data, model_name, dry_run, logger, candidate_pool=None, start_index=0):
                s1_indices.append(start_index)
                # Chunk 0 fails over to index 1
                return "[00:00:00] raw text from stage1 chunk", candidate_pool[1]

            def fake_s2(raw_text, course_key, model_name, dry_run, logger, candidate_pool=None, start_index=0):
                s2_indices.append(start_index)
                # Stage 2 fails over to index 2 independently
                return "# polished text chunk", [], candidate_pool[2]

            with patch("api_transcribe.run_stage0_audio_conditioning", side_effect=fake_stage0), \
                 patch("api_transcribe.execute_stage1_chunk", side_effect=fake_s1), \
                 patch("api_transcribe.execute_stage2_chunk", side_effect=fake_s2), \
                 patch("api_transcribe.update_lexicon_with_audits", return_value=0), \
                 patch("api_transcribe.load_lexicon_memory", return_value={"courses": {}}):
                api_transcribe.process_single_audio(
                    audio_path=audio,
                    course_key="general",
                    model_name="gemini-3.8-flash",
                    segment_time_sec=900,
                    output_root=str(out_dir),
                    do_polish=True,
                    resume=True,
                    keep_scratch=True,
                    generate_srt=False,
                    dry_run=False,
                )

            # Chunk 0 ran Stage 1 at cursor 0 -> moved to 1; Chunk 1 was cached; Chunk 2 started Stage 1 at cursor 1!
            self.assertEqual(s1_indices, [0, 1])
            # Stage 2 ran on Chunk 0 (cursor 0 -> 2), Chunk 1 resumed-raw (cursor 2), Chunk 2 (cursor 2)!
            self.assertEqual(s2_indices, [0, 2, 2])


if __name__ == "__main__":
    unittest.main()
