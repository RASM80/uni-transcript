#!/usr/bin/env python3
"""
test_web_batch_system.py - Unit & Integration Tests for Web Batch, Schedule & Geo-Guard System
"""

import datetime
import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from course_schedule import (
    compute_session_state,
    get_all_semester_sessions,
    link_audio_to_session,
    load_course_schedule,
    safe_recycle_audio_file,
    save_course_schedule,
    toggle_session_cancellation,
)
from geo_guard import (
    GeoCheckFailedException,
    IranianIPBlockedException,
    clear_geo_cache,
    set_mock_geo_data,
    verify_outbound_ip,
)
from jalali_utils import (
    format_jalali_date,
    get_jalali_day_of_week,
    get_persian_day_name,
    gregorian_to_jalali,
    jalali_to_gregorian,
    parse_jalali_string,
    to_latin_digits,
    to_persian_digits,
)
from api_transcribe import (
    compute_file_sha256,
    load_batch_manifest,
    load_batch_registry,
    save_batch_manifest,
    save_batch_registry,
    sync_batch_status,
)


class TestGeoGuard(unittest.TestCase):
    def setUp(self):
        clear_geo_cache()

    def tearDown(self):
        set_mock_geo_data(None)
        clear_geo_cache()

    def test_geo_guard_iran_ip_blocked(self):
        set_mock_geo_data({"country": "IR", "ip": "5.200.10.5"})
        with self.assertRaises(IranianIPBlockedException):
            verify_outbound_ip(force_refresh=True)

    def test_geo_guard_foreign_ip_allowed(self):
        set_mock_geo_data({"country": "DE", "ip": "138.201.50.10"})
        res = verify_outbound_ip(force_refresh=True)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["country"], "DE")

    def test_geo_guard_caching(self):
        set_mock_geo_data({"country": "NL", "ip": "185.10.20.30"}, clear_cache=True)
        res1 = verify_outbound_ip(force_refresh=True)
        set_mock_geo_data({"country": "FR", "ip": "185.10.20.99"}, clear_cache=False)
        # Should return cached NL
        res2 = verify_outbound_ip(force_refresh=False)
        self.assertEqual(res2["country"], "NL")


class TestJalaliCalendar(unittest.TestCase):
    def test_gregorian_to_jalali_standard(self):
        # 2026-03-21 -> 1405-01-01 (Nowruz)
        jy, jm, jd = gregorian_to_jalali(2026, 3, 21)
        self.assertEqual((jy, jm, jd), (1405, 1, 1))

    def test_jalali_to_gregorian_roundtrip(self):
        test_dates = [
            (1403, 1, 1),
            (1403, 6, 31),
            (1403, 7, 1),
            (1403, 12, 29),
            (1404, 8, 15),
            (1405, 11, 20)
        ]
        for jy, jm, jd in test_dates:
            gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
            jy_back, jm_back, jd_back = gregorian_to_jalali(gy, gm, gd)
            self.assertEqual((jy, jm, jd), (jy_back, jm_back, jd_back))

    def test_jalali_day_of_week(self):
        # 1405-01-01 (2026-03-21) was Saturday (شنبه = 0)
        day_idx = get_jalali_day_of_week(1405, 1, 1)
        self.assertEqual(day_idx, 0)
        self.assertEqual(get_persian_day_name(day_idx), "شنبه")

    def test_persian_digit_formatting(self):
        self.assertEqual(to_persian_digits("1405/08/15"), "۱۴۰۵/۰۸/۱۵")
        self.assertEqual(to_latin_digits("۱۴۰۵/۰۸/۱۵"), "1405/08/15")


class TestCourseScheduleStateMachine(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.schedule_file = Path(self.test_dir) / "test_schedule.json"
        self.output_dir = Path(self.test_dir) / "output"
        self.voice_dir = Path(self.test_dir) / "Voice"
        self.output_dir.mkdir(parents=True)
        self.voice_dir.mkdir(parents=True)

        self.sample_schedule = {
            "version": "1.0",
            "semester": {
                "name": "تست",
                "start_date": "1405-07-01",
                "end_date": "1405-10-30"
            },
            "courses": [
                {
                    "id": "machines",
                    "title": "نظریه جامع ماشین‌ها",
                    "slots": [{"day": 1, "start_time": "09:00", "end_time": "10:30"}]
                }
            ],
            "session_overrides": {},
            "session_audio_links": {}
        }
        save_course_schedule(self.sample_schedule, self.schedule_file)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_missing_recording_state_for_past_date(self):
        # Past date without audio
        state = compute_session_state(
            session_key="machines:1405-07-05",
            jalali_date_str="1405-07-05",
            schedule_data=self.sample_schedule,
            output_root=self.output_dir,
            voice_root=self.voice_dir
        )
        self.assertEqual(state["state"], "Missing Recording")
        self.assertFalse(state["can_delete_audio"])

    def test_cancelled_override_state(self):
        toggle_session_cancellation("machines", "1405-07-05", is_cancelled=True, reason="تعطیل رسمی", file_path=self.schedule_file)
        sched = load_course_schedule(self.schedule_file)
        state = compute_session_state(
            session_key="machines:1405-07-05",
            jalali_date_str="1405-07-05",
            schedule_data=sched,
            output_root=self.output_dir,
            voice_root=self.voice_dir
        )
        self.assertEqual(state["state"], "Cancelled / Off")

    def test_recorded_and_transcribed_state(self):
        # Link audio file
        audio_name = "test_lecture.m4a"
        link_audio_to_session("machines", "1405-07-05", [audio_name], file_path=self.schedule_file)
        sched = load_course_schedule(self.schedule_file)

        # Before transcript exists: Pending Processing
        state1 = compute_session_state("machines:1405-07-05", "1405-07-05", sched, self.output_dir, self.voice_dir)
        self.assertEqual(state1["state"], "Pending Processing")

        # Create valid transcript output
        stem_dir = self.output_dir / "test_lecture"
        stem_dir.mkdir(parents=True)
        raw_txt = stem_dir / "test_lecture_raw.txt"
        raw_txt.write_text("این یک متن پیاده‌سازی آزمایشی معتبر بیش از صد کاراکتر برای تست سیستم است.", encoding="utf-8")

        state2 = compute_session_state("machines:1405-07-05", "1405-07-05", sched, self.output_dir, self.voice_dir)
        self.assertEqual(state2["state"], "Recorded & Transcribed")
        self.assertTrue(state2["can_delete_audio"])


class TestSafeAudioDeletion(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.voice_dir = Path(self.test_dir) / "Voice"
        self.output_dir = Path(self.test_dir) / "output"
        self.voice_dir.mkdir()
        self.output_dir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_cannot_delete_when_transcript_missing(self):
        audio_file = self.voice_dir / "lecture_part1.m4a"
        audio_file.write_bytes(b"dummy audio data")

        # Trying to delete without transcript must raise ValueError
        with self.assertRaises(ValueError):
            safe_recycle_audio_file("lecture_part1.m4a", voice_dir=self.voice_dir, output_dir=self.output_dir)

    def test_can_delete_when_transcript_verified(self):
        audio_file = self.voice_dir / "lecture_part1.m4a"
        audio_file.write_bytes(b"dummy audio data")

        # Create valid transcript
        lecture_dir = self.output_dir / "lecture_part1"
        lecture_dir.mkdir()
        (lecture_dir / "lecture_part1_raw.txt").write_text("متن معتبر تست بیش از صد کاراکتر جهت اطمینان از سلامت پیاده‌سازی.", encoding="utf-8")

        # Now deletion succeeds (recycled)
        success = safe_recycle_audio_file("lecture_part1.m4a", voice_dir=self.voice_dir, output_dir=self.output_dir)
        self.assertTrue(success)
        self.assertFalse(audio_file.exists())


class TestBatchRegistryAndManifest(unittest.TestCase):
    def test_sha256_computation(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"lecture audio stream bytes")
            tf_path = Path(tf.name)

        try:
            h = compute_file_sha256(tf_path)
            self.assertEqual(len(h), 64)
        finally:
            tf_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
