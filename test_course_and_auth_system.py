#!/usr/bin/env python3
"""
test_course_and_auth_system.py - Unit & Integration Tests for:
1. Course Schedule Management (Add, Edit, Remove, Time Slots)
2. Session Filtering (Past sessions + Future Week only; Far Future hidden by default)
3. Authentication Gate & Endpoints Security
"""

import datetime
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from course_schedule import (
    add_course,
    delete_course,
    get_all_semester_sessions,
    get_audio_file_assignments,
    link_audio_to_session,
    load_course_schedule,
    save_course_schedule,
    unlink_audio_from_session,
    update_course,
)
from server import app, _ACTIVE_SESSIONS, _FAILED_ATTEMPTS


class TestCourseManagement(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.sched_file = Path(self.test_dir) / "test_schedule.json"
        self.initial_data = {
            "version": "1.0",
            "semester": {
                "name": "نیم‌سال اول 1405-1406",
                "start_date": "1405-07-01",
                "end_date": "1405-10-30"
            },
            "courses": [
                {
                    "id": "course_a",
                    "title": "درس اول",
                    "instructor": "دکتر الف",
                    "color": "#3b82f6",
                    "slots": [
                        {"day": 0, "start_time": "08:00", "end_time": "09:30"}
                    ]
                }
            ],
            "session_overrides": {},
            "session_audio_links": {}
        }
        save_course_schedule(self.initial_data, self.sched_file)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_add_course_success(self):
        new_course_data = {
            "id": "course_b",
            "title": "سیستم‌های کنترل خطی",
            "instructor": "دکتر ب",
            "color": "#10b981",
            "slots": [
                {"day": 1, "start_time": "10:30", "end_time": "12:00"},
                {"day": 3, "start_time": "10:30", "end_time": "12:00"}
            ]
        }
        updated = add_course(new_course_data, self.sched_file)
        courses = updated.get("courses", [])
        self.assertEqual(len(courses), 2)
        added = next(c for c in courses if c["id"] == "course_b")
        self.assertEqual(added["title"], "سیستم‌های کنترل خطی")
        self.assertEqual(len(added["slots"]), 2)

    def test_add_course_duplicate_id_fails(self):
        duplicate_data = {
            "id": "course_a",
            "title": "تکراری",
            "slots": []
        }
        with self.assertRaises(ValueError):
            add_course(duplicate_data, self.sched_file)

    def test_update_course_details_and_timing(self):
        update_data = {
            "title": "درس اول (ویرایش شده)",
            "instructor": "استاد جدید",
            "color": "#8b5cf6",
            "slots": [
                {"day": 2, "start_time": "14:00", "end_time": "15:30"}
            ]
        }
        updated = update_course("course_a", update_data, self.sched_file)
        c = updated["courses"][0]
        self.assertEqual(c["title"], "درس اول (ویرایش شده)")
        self.assertEqual(c["instructor"], "استاد جدید")
        self.assertEqual(c["color"], "#8b5cf6")
        self.assertEqual(c["slots"][0]["day"], 2)
        self.assertEqual(c["slots"][0]["start_time"], "14:00")

    def test_delete_course_success(self):
        updated = delete_course("course_a", self.sched_file)
        self.assertEqual(len(updated["courses"]), 0)

        # Deleting non-existent course should raise ValueError
        with self.assertRaises(ValueError):
            delete_course("course_a", self.sched_file)


class TestSessionFutureWeekFiltering(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.voice_dir = Path(self.test_dir) / "Voice"
        self.output_dir = Path(self.test_dir) / "output"
        self.voice_dir.mkdir()
        self.output_dir.mkdir()

        # Semester covering Mehr to Dey 1405
        self.sched_data = {
            "version": "1.0",
            "semester": {
                "name": "نیم‌سال اول 1405-1406",
                "start_date": "1405-07-01",
                "end_date": "1405-10-30"
            },
            "courses": [
                {
                    "id": "machines",
                    "title": "ماشین‌های الکتریکی",
                    "slots": [
                        {"day": 0, "start_time": "09:00", "end_time": "10:30"},
                        {"day": 2, "start_time": "09:00", "end_time": "10:30"}
                    ]
                }
            ],
            "session_overrides": {},
            "session_audio_links": {}
        }

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_default_filter_excludes_far_future(self):
        # By default include_far_future is False, max_future_days is 7
        filtered_sessions = get_all_semester_sessions(
            self.sched_data,
            output_root=self.output_dir,
            voice_root=self.voice_dir,
            include_far_future=False,
            max_future_days=7
        )

        all_sessions = get_all_semester_sessions(
            self.sched_data,
            output_root=self.output_dir,
            voice_root=self.voice_dir,
            include_far_future=True
        )

        self.assertLess(len(filtered_sessions), len(all_sessions))

        # None of the filtered sessions should have days_diff > 7
        for s in filtered_sessions:
            self.assertFalse(s["is_far_future"])
            self.assertLessEqual(s["days_diff"], 7)

    def test_future_week_flags(self):
        sessions = get_all_semester_sessions(
            self.sched_data,
            output_root=self.output_dir,
            voice_root=self.voice_dir,
            include_far_future=False,
            max_future_days=7
        )

        # Check metadata attributes exist on all returned sessions
        for s in sessions:
            self.assertIn("is_past", s)
            self.assertIn("is_today", s)
            self.assertIn("is_future_week", s)
            self.assertIn("is_far_future", s)
            self.assertIn("days_diff", s)


class TestServerAuthAndEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        _ACTIVE_SESSIONS.clear()
        _FAILED_ATTEMPTS.clear()

    def test_unauthenticated_requests_are_blocked(self):
        # Endpoints must return 401 Unauthorized without session token
        res_sched = self.client.get("/api/schedule")
        self.assertEqual(res_sched.status_code, 401)

        res_courses = self.client.get("/api/courses")
        self.assertEqual(res_courses.status_code, 401)

        res_voice = self.client.get("/api/voice/files")
        self.assertEqual(res_voice.status_code, 401)

    def test_login_and_authenticated_flow(self):
        # 1. Login with wrong PIN
        res_fail = self.client.post("/api/auth/login", json={"pin": "wrong_pin"})
        self.assertEqual(res_fail.status_code, 401)

        # 2. Login with correct PIN (default: 123456)
        res_login = self.client.post("/api/auth/login", json={"pin": "123456"})
        self.assertEqual(res_login.status_code, 200)
        token = res_login.json()["token"]

        headers = {"Authorization": f"Bearer {token}"}

        # 3. Access schedule with auth
        res_sched = self.client.get("/api/schedule", headers=headers)
        self.assertEqual(res_sched.status_code, 200)
        data = res_sched.json()
        self.assertIn("sessions", data)
        self.assertIn("courses", data)

        # 4. Access courses list
        res_courses = self.client.get("/api/courses", headers=headers)
        self.assertEqual(res_courses.status_code, 200)

        # 5. Logout
        res_logout = self.client.post("/api/auth/logout", headers=headers)
        self.assertEqual(res_logout.status_code, 200)

        # 6. Verify token is invalidated
        res_sched_after = self.client.get("/api/schedule", headers=headers)
        self.assertEqual(res_sched_after.status_code, 401)

    def test_voice_file_assignment_and_unlinking_api(self):
        # Login
        res_login = self.client.post("/api/auth/login", json={"pin": "123456"})
        token = res_login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Link audio file to a session
        res_link = self.client.post("/api/sessions/link", headers=headers, json={
            "course_id": "power",
            "date_jalali": "1405-08-16",
            "audio_files": ["Pe 1.m4a"]
        })
        self.assertEqual(res_link.status_code, 200)

        # 2. Check voice files list returns assigned_to
        res_voice = self.client.get("/api/voice/files", headers=headers)
        self.assertEqual(res_voice.status_code, 200)
        files = res_voice.json()["files"]
        target = next((f for f in files if f["name"] == "Pe 1.m4a"), None)
        if target:
            self.assertTrue(len(target["assigned_to"]) > 0)
            self.assertEqual(target["assigned_to"][0]["course_id"], "power")

        # 3. Unlink audio file
        res_unlink = self.client.post("/api/sessions/unlink", headers=headers, json={
            "course_id": "power",
            "date_jalali": "1405-08-16",
            "audio_file": "Pe 1.m4a"
        })
        self.assertEqual(res_unlink.status_code, 200)

    def test_courses_crud_syncs_configs_and_preserves_on_delete(self):
        from unittest.mock import patch
        import config_loader
        import course_schedule

        res_login = self.client.post("/api/auth/login", json={"pin": "123456"})
        token = res_login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sched_path = tmp / "course_schedule.json"
            courses_path = tmp / "courses_config.json"
            lexicon_path = tmp / "lexicon_memory.json"

            save_course_schedule({
                "version": "1.0",
                "semester": {"name": "تست", "start_date": "1405-07-01", "end_date": "1405-10-30"},
                "courses": [],
                "session_overrides": {},
                "session_audio_links": {}
            }, sched_path)
            config_loader.atomic_save_json({
                "version": "1.0",
                "courses": {
                    "existing_c": {
                        "title": "قدیمی",
                        "description": "keep",
                        "aliases": ["existing_c"],
                        "filename_keywords": ["custom_kw"],
                        "whisper_prompt": "KEEP_WHISPER",
                        "glossary": "KEEP_GLOSSARY",
                        "base_lexicon": ["TermA"]
                    }
                },
                "default_schedule_courses": []
            }, courses_path)
            config_loader.atomic_save_json({
                "version": "1.1.0",
                "courses": {
                    "existing_c": {
                        "base_lexicon": ["TermA"],
                        "learned_corrections": {"خراب": {"corrected": "سالم", "count": 3}},
                        "provisional_corrections": {}
                    }
                }
            }, lexicon_path)

            with patch.object(course_schedule, "SCHEDULE_FILE_PATH", sched_path), \
                 patch.object(config_loader, "COURSES_CONFIG_PATH", courses_path), \
                 patch.object(config_loader, "LEXICON_MEMORY_PATH", lexicon_path):
                # 1. Create course with blank ID -> canonical auto-generated ID synced
                r_create = self.client.post("/api/courses", headers=headers, json={
                    "title": "Signals Course",
                    "id": "",
                    "instructor": "Dr X",
                    "color": "#3b82f6",
                    "slots": []
                })
                self.assertEqual(r_create.status_code, 200)
                created_id = r_create.json()["courses"][-1]["id"]
                cfg_after_create = config_loader.load_courses_config()
                self.assertIn(created_id, cfg_after_create["courses"])
                lex_after_create = json.loads(lexicon_path.read_text(encoding="utf-8"))
                self.assertIn(created_id, lex_after_create["courses"])

                # 2. Create existing_c in schedule then PUT -> non-destructive merge preserves whisper_prompt/glossary
                self.client.post("/api/courses", headers=headers, json={
                    "title": "قدیمی",
                    "id": "existing_c",
                    "slots": []
                })
                r_put = self.client.put("/api/courses/existing_c", headers=headers, json={
                    "title": "عنوان جدید"
                })
                self.assertEqual(r_put.status_code, 200)
                cfg_after_put = config_loader.load_courses_config()
                self.assertEqual(cfg_after_put["courses"]["existing_c"]["title"], "عنوان جدید")
                self.assertEqual(cfg_after_put["courses"]["existing_c"]["whisper_prompt"], "KEEP_WHISPER")
                self.assertEqual(cfg_after_put["courses"]["existing_c"]["filename_keywords"], ["custom_kw"])

                # 3. DELETE existing_c removes from schedule ONLY, preserves config & lexicon
                r_del = self.client.delete("/api/courses/existing_c", headers=headers)
                self.assertEqual(r_del.status_code, 200)
                sched_after_del = load_course_schedule(sched_path)
                self.assertFalse(any(c["id"] == "existing_c" for c in sched_after_del["courses"]))
                self.assertIn("existing_c", config_loader.load_courses_config()["courses"])
                lex_after_del = json.loads(lexicon_path.read_text(encoding="utf-8"))
                self.assertIn("خراب", lex_after_del["courses"]["existing_c"]["learned_corrections"])

                # 4. DELETE general is forbidden (HTTP 400)
                r_del_gen = self.client.delete("/api/courses/general", headers=headers)
                self.assertEqual(r_del_gen.status_code, 400)


class TestVoiceLinkingScheduleStore(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.sched_file = Path(self.test_dir) / "test_sched.json"
        self.sched_data = {
            "version": "1.0",
            "courses": [{"id": "machines", "title": "ماشین‌های الکتریکی", "slots": []}],
            "session_overrides": {},
            "session_audio_links": {}
        }
        save_course_schedule(self.sched_data, self.sched_file)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_link_unlink_and_assignments_mapping(self):
        # Link 2 files
        link_audio_to_session("machines", "1405-08-12", ["audio1.m4a", "audio2.m4a"], file_path=self.sched_file)
        
        # Verify assignments mapping
        assignments = get_audio_file_assignments(file_path=self.sched_file)
        self.assertIn("audio1.m4a", assignments)
        self.assertEqual(assignments["audio1.m4a"][0]["course_id"], "machines")
        self.assertEqual(assignments["audio1.m4a"][0]["date_jalali"], "1405-08-12")

        # Unlink audio1
        unlink_audio_from_session("machines", "1405-08-12", "audio1.m4a", file_path=self.sched_file)
        assignments_after = get_audio_file_assignments(file_path=self.sched_file)
        self.assertNotIn("audio1.m4a", assignments_after)
        self.assertIn("audio2.m4a", assignments_after)

        # Replace links
        link_audio_to_session("machines", "1405-08-12", ["audio3.m4a"], replace=True, file_path=self.sched_file)
        assignments_replaced = get_audio_file_assignments(file_path=self.sched_file)
        self.assertNotIn("audio2.m4a", assignments_replaced)
        self.assertIn("audio3.m4a", assignments_replaced)


if __name__ == "__main__":
    unittest.main()

