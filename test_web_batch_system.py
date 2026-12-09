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
    SUPPORTED_BATCH_MODELS,
    SUPPORTED_MODELS,
    cancel_batch_job,
    clear_entire_batch_cache,
    compute_file_sha256,
    delete_batch_job_record,
    delete_cloud_cached_file,
    load_batch_manifest,
    load_batch_registry,
    make_cloud_display_name,
    prune_batch_manifest,
    run_stage0_audio_conditioning,
    save_batch_manifest,
    save_batch_registry,
    submit_batch_pipeline,
    submit_direct_pipeline,
    sync_batch_manifest_with_cloud,
    sync_batch_status,
    upload_with_ttl_manifest,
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

    def test_supported_models_ordering(self):
        self.assertTrue(len(SUPPORTED_BATCH_MODELS) >= 5)
        self.assertEqual(SUPPORTED_BATCH_MODELS[0]["id"], "gemini-3.8-flash")
        ranks = [m["rank"] for m in SUPPORTED_BATCH_MODELS]
        self.assertEqual(ranks, sorted(ranks))

    def test_batch_job_cancel_and_delete(self):
        registry = load_batch_registry()
        mock_id = f"mock_job_{int(time.time())}"
        registry["batch_jobs"][mock_id] = {
            "job_id": mock_id,
            "state": "JOB_STATE_PENDING",
            "model": "gemini-3.8-flash",
            "items": [],
            "stems": ["test_lecture"]
        }
        save_batch_registry(registry)

        # Cancel job
        cancel_res = cancel_batch_job(mock_id, dry_run=True)
        self.assertEqual(cancel_res["status"], "cancelled")

        reg_after = load_batch_registry()
        self.assertEqual(reg_after["batch_jobs"][mock_id]["state"], "JOB_STATE_CANCELLED")

        # Delete job
        del_res = delete_batch_job_record(mock_id)
        self.assertEqual(del_res["status"], "deleted")
        reg_final = load_batch_registry()
        self.assertNotIn(mock_id, reg_final["batch_jobs"])

    def test_prune_batch_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            temp_manifest = Path(td) / "temp_manifest.json"
            from unittest.mock import MagicMock, patch
            mock_client = MagicMock()

            with patch("api_transcribe.BATCH_MANIFEST_FILE", temp_manifest), \
                 patch("api_transcribe.get_genai_client", return_value=mock_client):
                now = time.time()
                manifest = {
                    "test_expired_hash": {
                        "google_file_name": "files/expired",
                        "expires_at": now - 3600
                    },
                    "test_valid_hash": {
                        "google_file_name": "files/valid",
                        "expires_at": now + 72000
                    }
                }
                save_batch_manifest(manifest)
                res = prune_batch_manifest(delete_remote=True)
                self.assertEqual(res["pruned_count"], 1)
                self.assertEqual(res["remaining_count"], 1)
                mock_client.files.delete.assert_called_with(name="files/expired")

                manifest_after = load_batch_manifest()
                self.assertNotIn("test_expired_hash", manifest_after)
                self.assertIn("test_valid_hash", manifest_after)

    def test_delete_cloud_cached_file(self):
        with tempfile.TemporaryDirectory() as td:
            temp_manifest = Path(td) / "temp_manifest.json"
            from unittest.mock import MagicMock, patch
            mock_client = MagicMock()

            with patch("api_transcribe.BATCH_MANIFEST_FILE", temp_manifest), \
                 patch("api_transcribe.get_genai_client", return_value=mock_client):
                manifest = {
                    "hash_to_delete": {
                        "google_file_name": "files/target_to_del",
                        "stem": "LectureDel",
                        "chunk_index": 0
                    }
                }
                save_batch_manifest(manifest)
                res = delete_cloud_cached_file("files/target_to_del")
                self.assertEqual(res["status"], "deleted")
                mock_client.files.delete.assert_called_with(name="files/target_to_del")

                manifest_after = load_batch_manifest()
                self.assertNotIn("hash_to_delete", manifest_after)

    def test_clear_entire_batch_cache(self):
        with tempfile.TemporaryDirectory() as td:
            temp_manifest = Path(td) / "temp_manifest.json"
            from unittest.mock import MagicMock, patch
            mock_client = MagicMock()
            mock_client.files.list.return_value = []

            with patch("api_transcribe.BATCH_MANIFEST_FILE", temp_manifest), \
                 patch("api_transcribe.get_genai_client", return_value=mock_client):
                manifest = {
                    "test_file_1": {"google_file_name": "files/f1"},
                    "test_file_2": {"google_file_name": "files/f2"}
                }
                save_batch_manifest(manifest)
                res = clear_entire_batch_cache(delete_remote=True)
                self.assertEqual(res["status"], "cleared")
                self.assertEqual(mock_client.files.delete.call_count, 2)

                manifest_after = load_batch_manifest()
                self.assertEqual(len(manifest_after), 0)

    def test_cloud_display_name_generation(self):
        name = make_cloud_display_name("PE I nov 10 p1", 2, "a1b2c3d4e5f6")
        self.assertTrue(name.startswith("unitranscript__PE_I_nov_10_p1__chk002__a1b2c3d4e5"))

    def test_stage0_chunk_caching(self):
        """Verifies that Stage 0 conditioning reuses cached chunks without running FFmpeg."""
        with tempfile.TemporaryDirectory() as td:
            temp_dir = Path(td)
            dummy_audio = temp_dir / "test_lecture.m4a"
            dummy_audio.write_bytes(b"dummy-audio-content" * 200)

            scratch_dir = temp_dir / ".scratch"
            scratch_dir.mkdir(parents=True)

            chunk0 = scratch_dir / "chunk_000.m4a"
            chunk1 = scratch_dir / "chunk_001.m4a"
            chunk0.write_bytes(b"chunk0-data" * 200)
            chunk1.write_bytes(b"chunk1-data" * 200)

            # Write manifest
            meta_path = scratch_dir / ".chunks_meta.json"
            meta_path.write_text(json.dumps({
                "source_size": dummy_audio.stat().st_size,
                "segment_time_sec": 900,
                "chunks": [
                    {"name": "chunk_000.m4a", "duration": 900.0},
                    {"name": "chunk_001.m4a", "duration": 450.0}
                ]
            }), encoding="utf-8")

            # Call conditioning - must return cached chunks without ffmpeg
            res = run_stage0_audio_conditioning(dummy_audio, scratch_dir, segment_time_sec=900)
            self.assertEqual(len(res), 2)
            self.assertEqual(res[0][0].name, "chunk_000.m4a")
            self.assertEqual(res[0][1], 900.0)
            self.assertEqual(res[1][0].name, "chunk_001.m4a")
            self.assertEqual(res[1][1], 450.0)

    def test_batch_model_fallback(self):
        """Verifies that batch pipeline falls back to lower tier model when first model fails."""
        from unittest.mock import MagicMock, patch

        mock_client = MagicMock()
        mock_job = MagicMock()
        mock_job.name = "batches/mock_fallback_job_123"
        mock_job.state = "JOB_STATE_PENDING"

        call_log = []

        def mock_batches_create(model, src):
            call_log.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("429 RESOURCE_EXHAUSTED: Rate limit exceeded on flagship model")
            return mock_job

        mock_client.batches.create.side_effect = mock_batches_create

        events = []
        def on_event(ev):
            events.append(ev)

        with tempfile.TemporaryDirectory() as td:
            temp_dir = Path(td)
            dummy_audio = temp_dir / "test_fallback.m4a"
            dummy_audio.write_bytes(b"test-audio-fallback" * 200)

            scratch_dir = temp_dir / "test_fallback" / ".scratch"
            scratch_dir.mkdir(parents=True)
            chunk0 = scratch_dir / "chunk_000.m4a"
            chunk0.write_bytes(b"chunk0" * 300)
            meta_path = scratch_dir / ".chunks_meta.json"
            meta_path.write_text(json.dumps({
                "source_size": dummy_audio.stat().st_size,
                "segment_time_sec": 900,
                "chunks": [{"name": "chunk_000.m4a", "duration": 300.0}]
            }), encoding="utf-8")

            with patch("api_transcribe.get_genai_client", return_value=mock_client), \
                 patch("api_transcribe.verify_outbound_ip", return_value="1.2.3.4"), \
                 patch("api_transcribe.upload_with_ttl_manifest", return_value=MagicMock(name="files/mock_file")):

                res = submit_batch_pipeline(
                    audio_files=[dummy_audio],
                    model_name="gemini-3.8-flash",
                    output_root=str(temp_dir),
                    detach=True,
                    auto_fallback=True,
                    candidate_models=["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash"],
                    progress_callback=on_event
                )

                # Verify first model was tried, failed, and fell back to second model
                self.assertIn("gemini-3.8-flash", call_log)
                self.assertIn("gemini-3.7-flash", call_log)
                self.assertEqual(res["model"], "gemini-3.7-flash")
                self.assertEqual(res["job_id"], "batches/mock_fallback_job_123")

                # Verify model_fallback event was emitted
                fallback_events = [e for e in events if e.get("stage") == "model_fallback"]
                self.assertTrue(len(fallback_events) >= 1)
                self.assertEqual(fallback_events[0]["failed_model"], "gemini-3.8-flash")
                self.assertEqual(fallback_events[0]["next_model"], "gemini-3.7-flash")

    def test_call_gemini_fallback_daily_quota_and_exhaustion(self):
        """Verifies that call_gemini_with_fallback emits next_model, handles daily quota, and marks exhaustion."""
        from unittest.mock import MagicMock
        from api_transcribe import (
            call_gemini_with_fallback,
            mark_model_exhausted,
            is_model_exhausted,
            clear_exhausted_models
        )

        clear_exhausted_models()
        try:
            mock_client = MagicMock()
            attempts = []

            def mock_gen(model, contents):
                attempts.append(model)
                if model == "gemini-3.8-flash":
                    raise RuntimeError("429 RESOURCE_EXHAUSTED: GenerateContent requests per day quota exceeded")
                mock_res = MagicMock()
                mock_part = MagicMock()
                mock_part.text = "این یک متن تستی است که طول آن بیشتر از پانزده کاراکتر است."
                mock_res.candidates = [MagicMock(content=MagicMock(parts=[mock_part]))]
                return mock_res

            mock_client.models.generate_content.side_effect = mock_gen

            events = []
            text, used_model = call_gemini_with_fallback(
                client=mock_client,
                contents=["test_prompt"],
                primary_model="gemini-3.8-flash",
                candidate_pool=["gemini-3.7-flash"],
                stage_name="TestFallback",
                progress_callback=lambda ev: events.append(ev)
            )

            self.assertEqual(used_model, "gemini-3.7-flash")
            self.assertTrue(is_model_exhausted("gemini-3.8-flash"))
            self.assertFalse(is_model_exhausted("gemini-3.7-flash"))

            fb_events = [e for e in events if e.get("stage") == "model_fallback"]
            self.assertEqual(len(fb_events), 1)
            self.assertEqual(fb_events[0]["failed_model"], "gemini-3.8-flash")
            self.assertEqual(fb_events[0]["next_model"], "gemini-3.7-flash")
            self.assertNotIn("undefined", fb_events[0]["message"])

            # Call again: verify gemini-3.8-flash is skipped automatically due to exhaustion
            attempts.clear()
            text2, used_model2 = call_gemini_with_fallback(
                client=mock_client,
                contents=["test_prompt"],
                primary_model="gemini-3.8-flash",
                candidate_pool=["gemini-3.7-flash"],
                stage_name="TestFallbackSecondCall"
            )
            self.assertEqual(used_model2, "gemini-3.7-flash")
            self.assertEqual(attempts, ["gemini-3.7-flash"])
        finally:
            clear_exhausted_models()


class TestBatchHubAPI(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from server import app, _ACTIVE_SESSIONS, _BATCH_SUBMISSION_TASKS, _ACTIVE_CANCEL_EVENTS
        self.client = TestClient(app)
        self.token = "test_token_batch_hub"
        _ACTIVE_SESSIONS[self.token] = time.time()
        _BATCH_SUBMISSION_TASKS.clear()
        _ACTIVE_CANCEL_EVENTS.clear()
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        from server import _BATCH_SUBMISSION_TASKS, _ACTIVE_CANCEL_EVENTS
        _BATCH_SUBMISSION_TASKS.clear()
        _ACTIVE_CANCEL_EVENTS.clear()

    def test_high_tpm_models_catalog(self):
        # 1. Verify 7 models in catalog
        self.assertEqual(len(SUPPORTED_MODELS), 7)
        # 2. Verify all are 250K TPM
        for m in SUPPORTED_MODELS:
            self.assertEqual(m.get("tpm"), 250_000)
            self.assertTrue(m.get("id"))
            self.assertTrue(m.get("name"))
        # 3. Verify rank 1 is gemini-3.8-flash
        self.assertEqual(SUPPORTED_MODELS[0]["id"], "gemini-3.8-flash")
        self.assertEqual(SUPPORTED_MODELS[0]["rank"], 1)
        # 4. Verify backward compatibility
        self.assertEqual(SUPPORTED_BATCH_MODELS, SUPPORTED_MODELS)

    def test_api_batch_models_endpoint(self):
        res = self.client.get("/api/batch/models", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("models", data)
        self.assertGreaterEqual(len(data["models"]), 1)
        self.assertTrue(data["models"][0].get("id"))
        self.assertIn("whisper_models", data)
        self.assertIn("default_engine", data)

    def test_api_batch_jobs_endpoint(self):
        res = self.client.get("/api/batch/jobs", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("jobs", data)

    def test_api_batch_manifest_endpoint(self):
        res = self.client.get("/api/batch/manifest", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("manifest", data)
        self.assertIn("count", data)

    def test_api_batch_submit_endpoint(self):
        # Submit with dry_run and empty files
        payload = {
            "audio_files": [],
            "model": "gemini-3.8-flash",
            "dry_run": True
        }
        res = self.client.post("/api/batch/submit", json=payload, headers=self.headers)
        self.assertEqual(res.status_code, 400)

    def test_api_batch_mutex_concurrency(self):
        import server as srv
        orig_worker = srv._JOB_WORKER_ACTIVE
        srv._JOB_WORKER_ACTIVE = True
        srv._BATCH_SUBMISSION_TASKS["running_task_fake"] = {
            "status": "running",
            "task_id": "running_task_fake",
            "updated_at": time.time()
        }
        try:
            payload = {
                "audio_files": ["Ac mag.m4a"],
                "model": "gemini-3.8-flash",
                "dry_run": True
            }
            res = self.client.post("/api/batch/submit", json=payload, headers=self.headers)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("status"), "queued")
            self.assertGreaterEqual(data.get("queue_position", 0), 1)
        finally:
            srv._JOB_FIFO_QUEUE.clear()
            srv._BATCH_SUBMISSION_TASKS.pop("running_task_fake", None)
            srv._JOB_WORKER_ACTIVE = orig_worker

    def test_api_batch_active_task_endpoint(self):
        res = self.client.get("/api/batch/active-task", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("active_task", data)

    def test_api_batch_sync_dry_run(self):
        res = self.client.post("/api/batch/sync", json={"dry_run": True}, headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data.get("status"), "ok")

    def test_api_batch_jobs_lifecycle(self):
        registry = load_batch_registry()
        mock_id = f"api_test_job_{int(time.time())}"
        registry["batch_jobs"][mock_id] = {
            "job_id": mock_id,
            "state": "JOB_STATE_PENDING",
            "model": "gemini-3.8-flash",
            "items": [
                {
                    "custom_id": "test_stem__chk000",
                    "stem": "test_stem",
                    "chunk_index": 0,
                    "status": "FAILED",
                    "error": "Simulated error for retry test"
                }
            ],
            "stems": ["test_stem"]
        }
        save_batch_registry(registry)

        # 1. Cancel endpoint
        cancel_res = self.client.post(f"/api/batch/jobs/{mock_id}/cancel", json={"dry_run": True}, headers=self.headers)
        self.assertEqual(cancel_res.status_code, 200)

        # 2. Retry endpoint
        retry_res = self.client.post(f"/api/batch/jobs/{mock_id}/retry", json={"dry_run": True}, headers=self.headers)
        self.assertEqual(retry_res.status_code, 200)
        retry_data = retry_res.json()
        self.assertEqual(retry_data.get("status"), "retry_submitted")

        # 3. Delete endpoint
        del_res = self.client.delete(f"/api/batch/jobs/{mock_id}", headers=self.headers)
        self.assertEqual(del_res.status_code, 200)

        # Verify deleted
        reg_after = load_batch_registry()
        self.assertNotIn(mock_id, reg_after["batch_jobs"])

    def test_api_batch_manifest_prune_endpoint(self):
        from unittest.mock import MagicMock, patch
        mock_client = MagicMock()
        with patch("api_transcribe.get_genai_client", return_value=mock_client):
            res = self.client.post("/api/batch/manifest/prune", headers=self.headers)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertIn("pruned_count", data)

    def test_api_batch_manifest_clear_and_delete_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            temp_manifest = Path(td) / "temp_manifest.json"
            from unittest.mock import MagicMock, patch
            mock_client = MagicMock()
            mock_client.files.list.return_value = []

            with patch("api_transcribe.BATCH_MANIFEST_FILE", temp_manifest), \
                 patch("server.BATCH_MANIFEST_FILE", temp_manifest, create=True), \
                 patch("api_transcribe.get_genai_client", return_value=mock_client):

                manifest = {
                    "api_test_hash": {
                        "google_file_name": "files/to_delete_via_api",
                        "stem": "ApiTestLecture",
                        "chunk_index": 0
                    }
                }
                save_batch_manifest(manifest)

                # 1. Delete single file endpoint
                del_res = self.client.post("/api/batch/manifest/delete", json={"google_file_name": "files/to_delete_via_api"}, headers=self.headers)
                self.assertEqual(del_res.status_code, 200)
                self.assertEqual(del_res.json().get("status"), "deleted")

                # 2. Clear entire cache endpoint
                clear_res = self.client.post("/api/batch/manifest/clear", headers=self.headers)
                self.assertEqual(clear_res.status_code, 200)
                self.assertEqual(clear_res.json().get("status"), "cleared")

                # 3. Sync manifest endpoint
                sync_res = self.client.post("/api/batch/manifest/sync", headers=self.headers)
                self.assertEqual(sync_res.status_code, 200)
                self.assertEqual(sync_res.json().get("status"), "synced")

    def test_api_batch_submit_async_task_flow(self):
        from unittest.mock import patch

        def mock_submit(*args, **kwargs):
            progress_callback = kwargs.get("progress_callback")
            if progress_callback:
                progress_callback({"stage": "start", "message": "شروع تست"})
                progress_callback({"stage": "all_chunks_ready", "total_chunks": 2, "chunks": []})
                progress_callback({"stage": "completed", "job_id": "mock_test_job_123", "model": kwargs.get("model_name", "gemini-3.8-flash")})
            return {"job_id": "mock_test_job_123", "model": kwargs.get("model_name", "gemini-3.8-flash"), "chunks_count": 2}

        with patch("server.submit_direct_pipeline", side_effect=mock_submit):
            payload = {
                "audio_files": ["Ac mag.m4a"],
                "model": "gemini-3.8-flash",
                "dry_run": True
            }
            res = self.client.post("/api/batch/submit", json=payload, headers=self.headers)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("status"), "started")
            task_id = data.get("task_id")
            self.assertTrue(bool(task_id))

            # Allow worker thread to run
            time.sleep(0.3)

            # Poll task status
            task_res = self.client.get(f"/api/batch/tasks/{task_id}", headers=self.headers)
            self.assertEqual(task_res.status_code, 200)
            task_data = task_res.json()
            self.assertIn(task_data.get("status"), ["running", "completed"])

    def test_submit_direct_pipeline_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            temp_out = Path(td) / "output"
            temp_scratch = temp_out / "direct_test_lecture" / ".scratch"
            temp_scratch.mkdir(parents=True, exist_ok=True)

            # Create dummy chunk files
            chunk0 = temp_scratch / "chunk_000.m4a"
            chunk1 = temp_scratch / "chunk_001.m4a"
            chunk0.write_bytes(b"dummy audio 0")
            chunk1.write_bytes(b"dummy audio 1")

            audio_file = Path(td) / "direct_test_lecture.m4a"
            audio_file.write_bytes(b"dummy full audio")

            events = []
            def on_progress(evt):
                events.append(evt)

            from unittest.mock import patch
            # Mock stage 0 to return our prepared dummy chunks (chunk_path, duration)
            def mock_stage0(*args, **kwargs):
                return [
                    (str(chunk0), 60.0),
                    (str(chunk1), 60.0),
                ]

            with patch("api_transcribe.run_stage0_audio_conditioning", side_effect=mock_stage0):
                res = submit_direct_pipeline(
                    audio_files=[audio_file],
                    course_key="ai",
                    model_name="gemini-3.8-flash",
                    output_root=str(temp_out),
                    dry_run=True,
                    progress_callback=on_progress
                )

            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["chunks_count"], 2)
            self.assertEqual(res["model"], "gemini-3.8-flash")

            # Verify deliverables created
            raw_txt = temp_out / "direct_test_lecture" / "direct_test_lecture_raw.txt"
            srt_file = temp_out / "direct_test_lecture" / "direct_test_lecture.srt"
            log_file = temp_out / "direct_test_lecture" / "direct_test_lecture_transcription.log"

            self.assertTrue(raw_txt.exists(), "Raw txt deliverable missing")
            self.assertTrue(srt_file.exists(), "SRT deliverable missing")
            self.assertTrue(log_file.exists(), "Log deliverable missing")

            # Check raw txt content has frontmatter
            content = raw_txt.read_text(encoding="utf-8")
            self.assertIn("---", content)
            self.assertIn("tags:", content)
            self.assertIn("lecture_notes", content)

            # Verify progress stages
            stages = [e.get("stage") for e in events]
            self.assertIn("start", stages)
            self.assertIn("chunk_transcribing", stages)
            self.assertIn("chunk_transcribed", stages)
            self.assertIn("completed", stages)


if __name__ == "__main__":
    unittest.main()
