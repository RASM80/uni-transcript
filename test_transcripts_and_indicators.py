#!/usr/bin/env python3
"""
test_transcripts_and_indicators.py - Comprehensive Verification for Transcripts UX, Audio Indicators & Persistent Settings
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from course_schedule import (
    _SCHEDULE_MUTEX,
    add_course,
    compute_session_state,
    delete_course,
    format_model_display_name,
    get_transcript_metadata,
    load_course_schedule,
    save_course_schedule,
    toggle_session_cancellation,
    update_course,
)
import server
from server import app


class TestTranscriptsUXAndIndicators(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="uni_trans_test_"))
        
        # Setup temporary directories
        self.test_voice_dir = self.tmp_dir / "Voice"
        self.test_output_dir = self.tmp_dir / "output"
        self.test_voice_dir.mkdir(parents=True, exist_ok=True)
        self.test_output_dir.mkdir(parents=True, exist_ok=True)

        self.test_sched_file = self.tmp_dir / "course_schedule.json"
        self.test_settings_file = self.tmp_dir / ".user_settings.json"

        # Patch server paths
        self.orig_voice_dir = server.VOICE_DIR
        self.orig_output_dir = server.OUTPUT_DIR
        self.orig_settings_file = server.USER_SETTINGS_FILE_PATH
        
        server.VOICE_DIR = self.test_voice_dir
        server.OUTPUT_DIR = self.test_output_dir
        server.USER_SETTINGS_FILE_PATH = self.test_settings_file

        from server import _ACTIVE_SESSIONS, _FAILED_ATTEMPTS
        _ACTIVE_SESSIONS.clear()
        _FAILED_ATTEMPTS.clear()

        # Login and obtain session token
        res = self.client.post("/api/auth/login", json={"pin": "123456"})
        self.assertEqual(res.status_code, 200)
        self.token = res.json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        server.VOICE_DIR = self.orig_voice_dir
        server.OUTPUT_DIR = self.orig_output_dir
        server.USER_SETTINGS_FILE_PATH = self.orig_settings_file
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_format_model_display_name(self):
        self.assertEqual(format_model_display_name("gemini-3-flash-preview"), "Gemini 3 Flash")
        self.assertEqual(format_model_display_name("gemini-3.8-flash"), "Gemini 3.8 Flash")
        self.assertEqual(format_model_display_name("gemini-2.5-flash"), "Gemini 2.5 Flash")
        self.assertEqual(format_model_display_name("gemini-2.5-pro"), "Gemini 2.5 Pro")
        self.assertEqual(format_model_display_name("models/gemini-2.5-flash"), "Gemini 2.5 Flash")
        self.assertEqual(format_model_display_name(""), "هوش مصنوعی نامشخص")

    def test_get_transcript_metadata_and_endpoints(self):
        stem = "test_lecture_1"
        lec_dir = self.test_output_dir / stem
        lec_dir.mkdir(parents=True, exist_ok=True)

        raw_file = lec_dir / f"{stem}_raw.txt"
        srt_file = lec_dir / f"{stem}.srt"
        log_file = lec_dir / f"{stem}_transcription.log"

        raw_content = "---\ntitle: \"تحلیل مدارهای مغناطیسی\"\ncourse: \"power\"\n---\n[00:00:00] این یک متن تستی است برای بررسی دقت پیاده‌سازی."
        raw_file.write_text(raw_content, encoding="utf-8")
        srt_file.write_text("1\n00:00:00,000 --> 00:00:05,000\nاین یک متن تستی است.", encoding="utf-8")
        log_file.write_text("Transcription completed on 2026-11-15T10:30:00\nModel: gemini-2.5-flash\nTotal Chunks: 1\nTotal Words: 12\n", encoding="utf-8")

        meta = get_transcript_metadata(stem, self.test_output_dir)
        self.assertTrue(meta["is_transcribed"])
        self.assertEqual(meta["model"], "gemini-2.5-flash")
        self.assertEqual(meta["model_display"], "Gemini 2.5 Flash")
        self.assertEqual(meta["word_count"], 12)
        self.assertTrue(meta["has_srt"])
        self.assertIn("۱۴۰۵", meta["completed_at_jalali"])

        # Also test with audio file present
        audio_file = self.test_voice_dir / f"{stem}.m4a"
        audio_file.write_bytes(b"dummy audio content")

        # Call GET /api/transcripts
        res = self.client.get("/api/transcripts", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        transcripts = data.get("transcripts", [])
        self.assertEqual(len(transcripts), 1)
        item = transcripts[0]
        self.assertEqual(item["stem"], stem)
        self.assertEqual(item["title"], "تحلیل مدارهای مغناطیسی")
        self.assertTrue(item["has_audio"])
        self.assertEqual(item["audio_filename"], f"{stem}.m4a")
        self.assertEqual(item["model_display"], "Gemini 2.5 Flash")

        # Test audio deletion/recycling: transcript must STILL be returned in /api/transcripts
        audio_file.unlink()
        res_after = self.client.get("/api/transcripts", headers=self.headers)
        self.assertEqual(res_after.status_code, 200)
        item_after = res_after.json()["transcripts"][0]
        self.assertEqual(item_after["stem"], stem)
        self.assertFalse(item_after["has_audio"])

    def test_transcript_detail_extension_stripping(self):
        stem = "circuits_part1"
        lec_dir = self.test_output_dir / stem
        lec_dir.mkdir(parents=True, exist_ok=True)
        (lec_dir / f"{stem}_raw.txt").write_text("متن جلسه اول مدارهای الکتریکی", encoding="utf-8")
        (lec_dir / f"{stem}.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nمتن", encoding="utf-8")

        # Request using stem with extension (e.g. from schedule passing filename)
        res_with_ext = self.client.get(f"/api/transcripts/{stem}.m4a", headers=self.headers)
        self.assertEqual(res_with_ext.status_code, 200)
        data_ext = res_with_ext.json()
        self.assertTrue(data_ext["has_transcript"])
        self.assertEqual(data_ext["stem"], stem)
        self.assertIn("مدارهای الکتریکی", data_ext["raw_text"])

        # Request using clean stem
        res_clean = self.client.get(f"/api/transcripts/{stem}", headers=self.headers)
        self.assertEqual(res_clean.status_code, 200)
        self.assertEqual(res_clean.json()["stem"], stem)

    def test_voice_files_transcription_indicators(self):
        # File 1: Has transcript
        stem1 = "lecture_done"
        audio1 = self.test_voice_dir / f"{stem1}.m4a"
        audio1.write_bytes(b"content 1")
        lec_dir1 = self.test_output_dir / stem1
        lec_dir1.mkdir(parents=True, exist_ok=True)
        (lec_dir1 / f"{stem1}_raw.txt").write_text("متن پیاده‌سازی شده برای تست فایل صوتی سیستم دانشگاه با حجم کافی.", encoding="utf-8")
        (lec_dir1 / f"{stem1}_transcription.log").write_text("Transcription completed on 2026-11-15T12:00:00\nModel: gemini-3.8-flash\nTotal Words: 20\n", encoding="utf-8")

        # File 2: Unprocessed (no transcript)
        stem2 = "lecture_pending"
        audio2 = self.test_voice_dir / f"{stem2}.mp3"
        audio2.write_bytes(b"content 2")

        res = self.client.get("/api/voice/files", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        files = res.json()["files"]
        self.assertEqual(len(files), 2)

        file1 = next(f for f in files if f["name"] == f"{stem1}.m4a")
        self.assertTrue(file1["is_transcribed"])
        self.assertEqual(file1["model_display"], "Gemini 3.8 Flash")
        self.assertTrue(file1["can_delete"])
        self.assertIsNotNone(file1["completed_at_jalali"])

        file2 = next(f for f in files if f["name"] == f"{stem2}.mp3")
        self.assertFalse(file2["is_transcribed"])
        self.assertIsNone(file2["model"])
        self.assertFalse(file2["can_delete"])

    def test_schedule_transcripts_ready_enrichment(self):
        stem = "schedule_audio_test"
        (self.test_voice_dir / f"{stem}.m4a").write_bytes(b"sound")
        lec_dir = self.test_output_dir / stem
        lec_dir.mkdir(parents=True, exist_ok=True)
        (lec_dir / f"{stem}_raw.txt").write_text("متن جلسه آزمایشی تقویم هفتگی با بیش از ۱۰۰ کاراکتر برای عبور از حد آستانه اعتبارسنجی سیستم پیاده‌سازی.", encoding="utf-8")
        (lec_dir / f"{stem}_transcription.log").write_text("Transcription completed on 2026-11-15T15:00:00\nModel: gemini-2.5-flash\nTotal Words: 25\n", encoding="utf-8")

        dummy_schedule = {
            "semester": {"start_date": "1405-07-01", "end_date": "1405-10-30"},
            "courses": [{"id": "power", "title": "الکترونیک قدرت", "color": "#10b981", "slots": []}],
            "session_audio_links": {
                "power:1405-08-20": [f"{stem}.m4a"]
            }
        }

        res = compute_session_state(
            session_key="power:1405-08-20",
            jalali_date_str="1405-08-20",
            schedule_data=dummy_schedule,
            output_root=self.test_output_dir,
            voice_root=self.test_voice_dir
        )

        self.assertEqual(res["state"], "Recorded & Transcribed")
        self.assertEqual(len(res["transcripts_ready"]), 1)
        ready_item = res["transcripts_ready"][0]
        self.assertEqual(ready_item["stem"], stem)
        self.assertEqual(ready_item["model_display"], "Gemini 2.5 Flash")
        self.assertIsNotNone(ready_item["completed_at_jalali"])

        self.assertIn("audio_details", res)
        self.assertEqual(len(res["audio_details"]), 1)
        ad = res["audio_details"][0]
        self.assertTrue(ad["is_transcribed"])
        self.assertEqual(ad["model_display"], "Gemini 2.5 Flash")

    def test_user_settings_persistence(self):
        # 1. GET default settings
        res1 = self.client.get("/api/user/settings", headers=self.headers)
        self.assertEqual(res1.status_code, 200)
        settings = res1.json()["settings"]
        self.assertEqual(settings["transcripts_order"], "date_desc")
        self.assertEqual(settings["transcripts_group"], "course")

        # 2. POST update settings
        new_delta = {
            "transcripts_order": "words_desc",
            "transcripts_group": "model",
            "voice_order": "size_desc",
            "voice_group": "status"
        }
        res2 = self.client.post("/api/user/settings", json={"settings": new_delta}, headers=self.headers)
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["settings"]["transcripts_order"], "words_desc")
        self.assertEqual(res2.json()["settings"]["transcripts_group"], "model")

        # 3. GET verify persistence
        res3 = self.client.get("/api/user/settings", headers=self.headers)
        self.assertEqual(res3.status_code, 200)
        saved = res3.json()["settings"]
        self.assertEqual(saved["transcripts_order"], "words_desc")
        self.assertEqual(saved["transcripts_group"], "model")
        self.assertEqual(saved["voice_order"], "size_desc")
        self.assertEqual(saved["voice_group"], "status")

    def test_schedule_mutation_thread_mutex(self):
        sched_file = self.tmp_dir / "test_mutex_schedule.json"
        save_course_schedule({"semester": {}, "courses": []}, sched_file)

        # Mutex must be unlocked initially
        self.assertFalse(_SCHEDULE_MUTEX.locked())

        # Test add_course
        add_course({
            "id": "c1",
            "title": "درس ۱",
            "color": "#3B82F6",
            "slots": [{"day": 0, "start_time": "08:00", "end_time": "09:30"}]
        }, file_path=sched_file)
        self.assertFalse(_SCHEDULE_MUTEX.locked())

        # Test update_course
        update_course("c1", {"title": "درس ۱ ویرایش‌شده"}, file_path=sched_file)
        self.assertFalse(_SCHEDULE_MUTEX.locked())

        # Test toggle_session_cancellation
        toggle_session_cancellation("c1", "1405-08-25", is_cancelled=True, file_path=sched_file)
        self.assertFalse(_SCHEDULE_MUTEX.locked())

        # Test delete_course
        delete_course("c1", file_path=sched_file)
        self.assertFalse(_SCHEDULE_MUTEX.locked())


if __name__ == "__main__":
    unittest.main()
