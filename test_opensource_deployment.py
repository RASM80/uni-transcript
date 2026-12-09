#!/usr/bin/env python3
"""
test_opensource_deployment.py - Automated Tests for Open-Source & Deployment Readiness

Covers:
- DATA_DIR fresh-clone seeding (EN/Gregorian) vs legacy root auto-migration (FA/Jalali)
- Salted scrypt PIN hashing, legacy plaintext PIN migration, /api/auth/change-pin
- Unauthenticated /api/status redaction + /healthz preflight endpoint
- Opt-in Geo-Guard disabled behavior & thread-safe IPv4 helper (no global socket patching)
- Flexible calendar & timing engine: Gregorian ISO dates, week start days, per-course
  start/end bounds, biweekly parity, ad_hoc/custom dates, undated courses, and
  collision-free multi-slot same-day session keys
- Headless .trash/ fallback in safe_recycle_audio_file
- Settings, Prompt Studio, Model Catalog, Semester, and Course AI Knowledge APIs
- Per-course custom prompt override & brace-safe rendering in api_transcribe.py
"""

import datetime
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import api_transcribe
import config_loader
import course_schedule
import geo_guard
import server


class TestDataDirSeedingAndMigration(unittest.TestCase):
    def test_fresh_clone_seeds_english_gregorian_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            empty_legacy = tmp_path / "empty_root"
            empty_legacy.mkdir()

            statuses = config_loader.ensure_data_dir_initialized(
                data_dir=data_dir,
                legacy_root=empty_legacy,
                templates_dir=config_loader.TEMPLATES_DIR,
            )
            self.assertEqual(statuses["courses_config.json"], "seeded")
            self.assertEqual(statuses["course_schedule.json"], "seeded")
            self.assertEqual(statuses["models_config.json"], "seeded")
            self.assertEqual(statuses["app_config.json"], "seeded")

            app_cfg = config_loader.load_app_config(path=data_dir / "app_config.json")
            self.assertEqual(app_cfg["ui_language"], "en")
            self.assertEqual(app_cfg["calendar_system"], "gregorian")
            self.assertEqual(app_cfg["week_start_day"], "mon")
            self.assertFalse(app_cfg["geo_guard_enabled"])
            self.assertFalse(app_cfg["setup_completed"])

    def test_legacy_root_auto_migrates_preserving_persian_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            legacy_root = tmp_path / "legacy"
            legacy_root.mkdir()
            (legacy_root / "courses_config.json").write_text(
                json.dumps({"version": "1.0", "courses": {"power": {"title": "Power"}}}),
                encoding="utf-8",
            )
            (legacy_root / "course_schedule.json").write_text(
                json.dumps({"version": "1.0", "semester": {"start_date": "1405-07-01", "end_date": "1405-10-30"}, "courses": []}),
                encoding="utf-8",
            )

            statuses = config_loader.ensure_data_dir_initialized(
                data_dir=data_dir,
                legacy_root=legacy_root,
                templates_dir=config_loader.TEMPLATES_DIR,
            )
            self.assertEqual(statuses["courses_config.json"], "migrated")
            self.assertEqual(statuses["course_schedule.json"], "migrated")

            app_cfg = config_loader.load_app_config(path=data_dir / "app_config.json")
            self.assertEqual(app_cfg["ui_language"], "fa")
            self.assertEqual(app_cfg["calendar_system"], "jalali")
            self.assertTrue(app_cfg["geo_guard_enabled"])
            self.assertTrue(app_cfg["setup_completed"])


class TestAuthHardeningAndGeoGuard(unittest.TestCase):
    def test_legacy_plaintext_pin_upgrades_to_scrypt_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth_file = Path(tmp) / ".web_auth.json"
            auth_file.write_text(json.dumps({"pin": "987654"}), encoding="utf-8")

            upgraded = server.ensure_auth_initialized(auth_path=auth_file)
            self.assertIn("pin_hash", upgraded)
            self.assertIn("pin_salt", upgraded)
            self.assertNotIn("pin", upgraded)
            self.assertFalse(upgraded["is_default"])
            self.assertTrue(server.verify_pin("987654", auth_path=auth_file))
            self.assertFalse(server.verify_pin("123456", auth_path=auth_file))

            server.set_new_pin("445566", auth_path=auth_file)
            self.assertTrue(server.verify_pin("445566", auth_path=auth_file))
            self.assertFalse(server.verify_pin("987654", auth_path=auth_file))

    def test_geo_guard_disabled_skips_network_and_preserves_socket(self):
        orig_getaddrinfo = socket.getaddrinfo
        geo_guard.set_mock_geo_data(None)
        geo_guard.clear_geo_cache()
        with mock.patch.object(geo_guard, "is_geo_guard_enabled", return_value=False):
            res = geo_guard.verify_outbound_ip(force_refresh=True)
            self.assertEqual(res["status"], "disabled")
            self.assertFalse(res["enabled"])
        self.assertIs(socket.getaddrinfo, orig_getaddrinfo)


class TestFlexibleCalendarAndTimingEngine(unittest.TestCase):
    def test_gregorian_per_course_dates_biweekly_adhoc_and_multislot(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "output"
            voice_dir = tmp_path / "Voice"
            out_dir.mkdir()
            voice_dir.mkdir()

            # 2026-09-07 is Monday (day index 2 in Sat=0..Fri=6)
            sched = {
                "version": "2.0",
                "semester": {
                    "name": "Fall 2026",
                    "start_date": "2026-09-07",
                    "end_date": "2026-09-28",
                    "calendar_system": "gregorian",
                    "week_start_day": "mon",
                    "timezone": "UTC",
                },
                "courses": [
                    {
                        "id": "cs101",
                        "title": "Intro CS",
                        "schedule_mode": "weekly",
                        "start_date": "2026-09-07",
                        "end_date": "2026-09-14",
                        "slots": [
                            {"day": 2, "start_time": "09:00", "end_time": "10:30"},
                            {"day": 2, "start_time": "14:00", "end_time": "15:30"},
                        ],
                        "custom_dates": [],
                    },
                    {
                        "id": "lab_bio",
                        "title": "Bio Lab",
                        "schedule_mode": "biweekly",
                        "start_date": "2026-09-07",
                        "end_date": "2026-09-28",
                        "week_parity": 0,
                        "slots": [{"day": 2, "start_time": "11:00", "end_time": "12:30"}],
                        "custom_dates": [],
                    },
                    {
                        "id": "workshop",
                        "title": "Special Seminar",
                        "schedule_mode": "ad_hoc",
                        "slots": [],
                        "custom_dates": [
                            {"date": "2026-09-16", "start_time": "16:00", "end_time": "18:00", "label": "Guest Talk"}
                        ],
                    },
                ],
                "session_overrides": {},
                "session_audio_links": {},
            }

            sessions = course_schedule.get_all_semester_sessions(
                schedule_data=sched,
                output_root=out_dir,
                voice_root=voice_dir,
                include_far_future=True,
                calendar_system="gregorian",
                week_start_day="mon",
                ui_language="en",
                timezone_name="UTC",
            )

            # cs101: limited to Sept 7 and Sept 14 (2 Mondays x 2 slots/day = 4 sessions, collision-free keys)
            cs_sessions = [s for s in sessions if s["course_id"] == "cs101"]
            self.assertEqual(len(cs_sessions), 4)
            cs_keys = {s["session_key"] for s in cs_sessions}
            self.assertIn("cs101:2026-09-07@09:00", cs_keys)
            self.assertIn("cs101:2026-09-07@14:00", cs_keys)
            self.assertIn("cs101:2026-09-14@09:00", cs_keys)
            self.assertNotIn("cs101:2026-09-21@09:00", cs_keys)

            # lab_bio: biweekly parity 0 across Sept 7..28 -> Sept 7 and Sept 21 (2 sessions)
            lab_sessions = [s for s in sessions if s["course_id"] == "lab_bio"]
            self.assertEqual([s["iso_date"] for s in lab_sessions], ["2026-09-07", "2026-09-21"])
            self.assertEqual(lab_sessions[0]["session_key"], "lab_bio:2026-09-07")

            # workshop: ad_hoc single custom date
            wk_sessions = [s for s in sessions if s["course_id"] == "workshop"]
            self.assertEqual(len(wk_sessions), 1)
            self.assertEqual(wk_sessions[0]["iso_date"], "2026-09-16")
            self.assertTrue(wk_sessions[0]["is_custom_session"])
            self.assertEqual(wk_sessions[0]["custom_label"], "Guest Talk")

    def test_headless_trash_fallback_when_send2trash_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            voice_dir = tmp_path / "Voice"
            out_dir = tmp_path / "output"
            trash_dir = tmp_path / ".trash"
            voice_dir.mkdir()
            (out_dir / "lec1").mkdir(parents=True)
            audio = voice_dir / "lec1.m4a"
            audio.write_bytes(b"fake audio")
            (out_dir / "lec1" / "lec1_raw.txt").write_text("Verified transcript " * 20, encoding="utf-8")

            with mock.patch.object(course_schedule.send2trash, "send2trash", side_effect=OSError("No desktop trash")):
                ok = course_schedule.safe_recycle_audio_file(
                    "lec1.m4a",
                    voice_dir=voice_dir,
                    output_dir=out_dir,
                    trash_dir=trash_dir,
                )
            self.assertTrue(ok)
            self.assertFalse(audio.exists())
            moved = list(trash_dir.glob("*lec1.m4a"))
            self.assertEqual(len(moved), 1)


class TestSettingsPromptModelAndCourseAPIs(unittest.TestCase):
    def test_full_config_prompt_model_and_course_ai_api_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            empty_root = tmp_path / "empty"
            empty_root.mkdir()
            config_loader.ensure_data_dir_initialized(
                data_dir=data_dir,
                legacy_root=empty_root,
                templates_dir=config_loader.TEMPLATES_DIR,
            )

            with (
                mock.patch.object(config_loader, "DATA_DIR", data_dir),
                mock.patch.object(config_loader, "APP_CONFIG_PATH", data_dir / "app_config.json"),
                mock.patch.object(config_loader, "COURSES_CONFIG_PATH", data_dir / "courses_config.json"),
                mock.patch.object(config_loader, "PROMPTS_CONFIG_PATH", data_dir / "prompts_config.json"),
                mock.patch.object(config_loader, "MODELS_CONFIG_PATH", data_dir / "models_config.json"),
                mock.patch.object(config_loader, "LEXICON_MEMORY_PATH", data_dir / "lexicon_memory.json"),
                mock.patch.object(config_loader, "COURSE_SCHEDULE_PATH", data_dir / "course_schedule.json"),
                mock.patch.object(course_schedule, "SCHEDULE_FILE_PATH", data_dir / "course_schedule.json"),
                mock.patch.object(server, "AUTH_FILE", data_dir / ".web_auth.json"),
                mock.patch.object(server, "SESSIONS_FILE", data_dir / ".web_sessions.json"),
            ):
                client = TestClient(server.app)

                # 1. Healthz & unauthenticated status redaction
                hz = client.get("/healthz")
                self.assertEqual(hz.status_code, 200)
                self.assertIn("ffmpeg_ok", hz.json())

                unauth_st = client.get("/api/status")
                self.assertEqual(unauth_st.status_code, 200)
                self.assertFalse(unauth_st.json()["authenticated"])
                self.assertNotIn("geo", unauth_st.json())
                self.assertNotIn("batch_jobs", unauth_st.json())

                # 2. Authenticate with default PIN
                login_res = client.post("/api/auth/login", json={"pin": "123456"})
                self.assertEqual(login_res.status_code, 200)

                # 3. Update app config with API key -> verify secret is never returned raw
                put_cfg = client.put("/api/config/app", json={
                    "ui_language": "en",
                    "calendar_system": "gregorian",
                    "geo_guard_enabled": False,
                    "default_polish": True,
                    "chunk_minutes": 10,
                    "gemini_api_key": "AIzaSecretTestKey1234567890",
                })
                self.assertEqual(put_cfg.status_code, 200)
                pub = put_cfg.json()["config"]
                self.assertNotIn("gemini_api_key", pub)
                self.assertTrue(pub["has_gemini_api_key"])
                self.assertEqual(pub["gemini_api_key_masked"], "AIza...7890")
                self.assertEqual(pub["chunk_minutes"], 10)
                self.assertTrue(pub["default_polish"])

                # 4. Update global prompts & test custom per-course prompt override + safe braces
                put_pr = client.put("/api/config/prompts", json={
                    "stage_1_system_prompt": "Global {x} prompt {course_lexicon} | {learned_corrections}",
                })
                self.assertEqual(put_pr.status_code, 200)

                # 5. Create course with per-course dates, biweekly mode, and custom AI prompt
                c_res = client.post("/api/courses", json={
                    "id": "quantum",
                    "title": "Quantum Mechanics",
                    "instructor": "Prof. Feynman",
                    "color": "#8b5cf6",
                    "schedule_mode": "biweekly",
                    "start_date": "2026-09-01",
                    "end_date": "2026-11-30",
                    "slots": [{"day": 2, "start_time": "10:00", "end_time": "11:30"}],
                    "language": "en",
                    "description": "Wavefunctions and operators",
                    "filename_keywords": "qm, quantum",
                    "base_lexicon": "Hamiltonian, ket, bra",
                    "custom_stage1_prompt": "Quantum-specific {literal_brace} {course_lexicon}",
                })
                self.assertEqual(c_res.status_code, 200)
                created = next(c for c in c_res.json()["courses"] if c["id"] == "quantum")
                self.assertEqual(created["schedule_mode"], "biweekly")
                self.assertEqual(created["start_date"], "2026-09-01")
                self.assertEqual(created["description"], "Wavefunctions and operators")
                self.assertIn("Hamiltonian", created["base_lexicon"])

                # Verify api_transcribe resolves per-course override safely without KeyError on {literal_brace}
                mem = api_transcribe.load_lexicon_memory(data_dir / "lexicon_memory.json")
                rendered = api_transcribe.render_stage1_prompt("quantum", mem)
                self.assertIn("Quantum-specific {literal_brace}", rendered)
                self.assertIn("Hamiltonian", rendered)

                # 6. Editable Model Catalog API
                m_res = client.put("/api/config/models", json={
                    "models": [
                        {"id": "gemini-custom-flash", "name": "Custom Flash", "rpd": 1000, "rank": 1, "enabled": True}
                    ]
                })
                self.assertEqual(m_res.status_code, 200)
                bm = client.get("/api/batch/models")
                self.assertEqual(bm.status_code, 200)
                self.assertEqual(bm.json()["models"][0]["id"], "gemini-custom-flash")

                # 7. Change PIN endpoint
                cp = client.post("/api/auth/change-pin", json={"current_pin": "123456", "new_pin": "654321"})
                self.assertEqual(cp.status_code, 200)
                self.assertTrue(server.verify_pin("654321", auth_path=data_dir / ".web_auth.json"))


class TestSecurityFifoNotesAndCalendarConversion(unittest.TestCase):
    def test_upload_rejects_traversal_bad_ext_and_oversized_chunk(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            voice_dir = tmp_path / "Voice"
            voice_dir.mkdir()
            auth_file = tmp_path / ".web_auth.json"
            sess_file = tmp_path / ".web_sessions.json"
            with (
                mock.patch.object(server, "VOICE_DIR", voice_dir),
                mock.patch.object(server, "AUTH_FILE", auth_file),
                mock.patch.object(server, "SESSIONS_FILE", sess_file),
                mock.patch.object(server, "MAX_UPLOAD_CHUNK_BYTES", 32),
            ):
                client = TestClient(server.app)
                client.post("/api/auth/login", json={"pin": "123456"})

                # Path traversal upload_id rejected on /api/upload and /api/upload/abort
                r1 = client.post(
                    "/api/upload",
                    data={"upload_id": "../escape", "chunk_index": "0", "total_chunks": "1", "filename": "lec.m4a"},
                    files={"chunk_file": ("lec.m4a", b"abc", "audio/mp4")},
                )
                self.assertEqual(r1.status_code, 400)

                r2 = client.post("/api/upload/abort", data={"upload_id": "../../etc"})
                self.assertEqual(r2.status_code, 400)

                # Non-audio extension rejected
                r3 = client.post(
                    "/api/upload",
                    data={"upload_id": "valid_id_1234", "chunk_index": "0", "total_chunks": "1", "filename": "evil.py"},
                    files={"chunk_file": ("evil.py", b"print(1)", "text/plain")},
                )
                self.assertEqual(r3.status_code, 400)

                # Oversized chunk rejected with HTTP 413
                r4 = client.post(
                    "/api/upload",
                    data={"upload_id": "valid_id_1234", "chunk_index": "0", "total_chunks": "1", "filename": "lec.m4a"},
                    files={"chunk_file": ("lec.m4a", b"x" * 64, "audio/mp4")},
                )
                self.assertEqual(r4.status_code, 413)

    def test_calendar_switch_auto_converts_semester_and_course_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            sched_path = Path(tmp) / "course_schedule.json"
            sched_path.write_text(json.dumps({
                "version": "2.0",
                "semester": {
                    "name": "Fall",
                    "start_date": "1405-07-01",
                    "end_date": "1405-10-30",
                    "calendar_system": "jalali",
                    "week_start_day": "sat",
                    "timezone": "Asia/Tehran",
                },
                "courses": [{
                    "id": "c1",
                    "title": "Course 1",
                    "start_date": "1405-07-05",
                    "end_date": "1405-09-15",
                    "slots": [],
                    "custom_dates": [{"date": "1405-08-01", "start_time": "10:00", "end_time": "11:00", "label": "Lab"}],
                }],
                "session_overrides": {},
                "session_audio_links": {},
            }), encoding="utf-8")

            updated = course_schedule.update_semester_settings({"calendar_system": "gregorian"}, file_path=sched_path)
            self.assertEqual(updated["semester"]["calendar_system"], "gregorian")
            self.assertTrue(updated["semester"]["start_date"].startswith("2026-"))
            self.assertTrue(updated["courses"][0]["start_date"].startswith("2026-"))
            self.assertTrue(updated["courses"][0]["custom_dates"][0]["date"].startswith("2026-"))

    def test_transcript_endpoint_returns_polished_notes_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "output"
            voice_dir = tmp_path / "Voice"
            (out_dir / "lec_polished").mkdir(parents=True)
            voice_dir.mkdir()
            (out_dir / "lec_polished" / "lec_polished_raw.txt").write_text("[00:00:00] Raw text here " * 5, encoding="utf-8")
            (out_dir / "lec_polished" / "lec_polished_notes.md").write_text("## Polished Study Notes\nKey theorem.", encoding="utf-8")
            auth_file = tmp_path / ".web_auth.json"
            sess_file = tmp_path / ".web_sessions.json"

            with (
                mock.patch.object(server, "OUTPUT_DIR", out_dir),
                mock.patch.object(server, "VOICE_DIR", voice_dir),
                mock.patch.object(server, "AUTH_FILE", auth_file),
                mock.patch.object(server, "SESSIONS_FILE", sess_file),
            ):
                client = TestClient(server.app)
                client.post("/api/auth/login", json={"pin": "123456"})
                res = client.get("/api/transcripts/lec_polished")
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertTrue(body["has_polished_notes"])
                self.assertIn("Polished Study Notes", body["polished_notes"])

    def test_fifo_queue_accepts_concurrent_submission_without_409(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            voice_dir = tmp_path / "Voice"
            voice_dir.mkdir()
            (voice_dir / "sample.m4a").write_bytes(b"audio")
            auth_file = tmp_path / ".web_auth.json"
            sess_file = tmp_path / ".web_sessions.json"

            orig_tasks = dict(server._BATCH_SUBMISSION_TASKS)
            orig_worker = server._JOB_WORKER_ACTIVE
            try:
                server._BATCH_SUBMISSION_TASKS.clear()
                server._BATCH_SUBMISSION_TASKS["busy_1"] = {"task_id": "busy_1", "status": "running", "updated_at": 9e12}
                server._JOB_WORKER_ACTIVE = True
                server._JOB_FIFO_QUEUE.clear()

                with (
                    mock.patch.object(server, "VOICE_DIR", voice_dir),
                    mock.patch.object(server, "AUTH_FILE", auth_file),
                    mock.patch.object(server, "SESSIONS_FILE", sess_file),
                ):
                    client = TestClient(server.app)
                    client.post("/api/auth/login", json={"pin": "123456"})
                    res = client.post("/api/batch/submit", json={"audio_files": ["sample.m4a"], "dry_run": True})
                    self.assertEqual(res.status_code, 200)
                    data = res.json()
                    self.assertEqual(data["status"], "queued")
                    self.assertEqual(data["queue_position"], 1)

                    q_res = client.get("/api/batch/queue")
                    self.assertEqual(q_res.status_code, 200)
                    self.assertEqual(q_res.json()["queued_count"], 1)
            finally:
                server._JOB_FIFO_QUEUE.clear()
                server._BATCH_SUBMISSION_TASKS.clear()
                server._BATCH_SUBMISSION_TASKS.update(orig_tasks)
                server._JOB_WORKER_ACTIVE = orig_worker

    def test_english_audit_preserves_casing_without_persian_mangling(self):
        with tempfile.TemporaryDirectory() as tmp:
            lex_path = Path(tmp) / "lex.json"
            audits = [{"misheard": "New Man Pearson", "corrected": "Neyman-Pearson", "type": "term"}]
            api_transcribe.update_lexicon_with_audits(lex_path, "statinf", audits, "lec_1")
            mem = api_transcribe.load_lexicon_memory(lex_path)
            prov = mem["courses"]["statinf"]["provisional_corrections"]
            self.assertIn("New Man Pearson", prov)
            self.assertEqual(prov["New Man Pearson"]["corrected"], "Neyman-Pearson")


if __name__ == "__main__":
    unittest.main()
