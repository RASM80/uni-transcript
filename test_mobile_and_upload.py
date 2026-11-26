#!/usr/bin/env python3
"""
test_mobile_and_upload.py - Automated Tests for Multi-Upload Engine & Mobile Frontend Routing

Verifies:
1. Root user-agent detection & view dispatching.
2. View override via ?view= param and view_mode cookie.
3. Dedicated /mobile route.
4. Range-enabled audio streaming endpoint (/api/audio/{filename}).
5. Concurrent chunk upload staging isolation and abort cleanup.
"""

import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from server import app, VOICE_DIR, _ACTIVE_SESSIONS


class TestMobileRoutingAndUpload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        # Authorize test client session
        cls.auth_token = "test_auth_token_mobile_upload"
        _ACTIVE_SESSIONS[cls.auth_token] = 9999999999.0
        cls.client.cookies.set("uni_session", cls.auth_token)

    def setUp(self):
        # Clear view_mode cookie between tests
        if "view_mode" in self.client.cookies:
            del self.client.cookies["view_mode"]

    def test_mobile_explicit_route(self):
        """GET /mobile should return status 200 and serve mobile.html."""
        res = self.client.get("/mobile")
        self.assertEqual(res.status_code, 200)
        self.assertIn("mobile-app-wrapper", res.text)
        self.assertIn("mobile-bottom-nav", res.text)

    def test_root_desktop_user_agent(self):
        """GET / with desktop User-Agent should default to index.html."""
        desktop_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"
        res = self.client.get("/", headers={"User-Agent": desktop_ua})
        self.assertEqual(res.status_code, 200)
        self.assertIn("app-screen-wrapper", res.text)
        self.assertIn("nav-tabs", res.text)

    def test_root_mobile_user_agent(self):
        """GET / with mobile User-Agent should automatically serve mobile.html."""
        mobile_ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"
        res = self.client.get("/", headers={"User-Agent": mobile_ua})
        self.assertEqual(res.status_code, 200)
        self.assertIn("mobile-app-wrapper", res.text)
        self.assertIn("mobile-bottom-nav", res.text)

    def test_view_param_and_cookie_override(self):
        """GET /?view=mobile should set cookie and serve mobile.html even from desktop UA."""
        desktop_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        res = self.client.get("/?view=mobile", headers={"User-Agent": desktop_ua})
        self.assertEqual(res.status_code, 200)
        self.assertIn("mobile-app-wrapper", res.text)
        self.assertIn("view_mode=mobile", res.headers.get("set-cookie", ""))

        # Subsequent request with cookie should keep mobile view
        res2 = self.client.get("/", headers={"User-Agent": desktop_ua}, cookies={"view_mode": "mobile"})
        self.assertEqual(res2.status_code, 200)
        self.assertIn("mobile-app-wrapper", res2.text)

    def test_audio_streaming_range_request(self):
        """GET /api/audio/{filename} should handle HTTP 206 Partial Content Range requests."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_voice = Path(tmp_dir)
            test_audio = tmp_voice / "test_stream_lecture.m4a"
            # 100 KB test payload
            dummy_data = b"M4A_HEADER" + (b"X" * 102400)
            test_audio.write_bytes(dummy_data)

            with patch("server.VOICE_DIR", tmp_voice):
                # Full request
                res_full = self.client.get(f"/api/audio/{test_audio.name}")
                self.assertEqual(res_full.status_code, 200)
                self.assertEqual(res_full.headers.get("accept-ranges"), "bytes")
                self.assertEqual(len(res_full.content), len(dummy_data))

                # Range request: first 500 bytes
                res_range = self.client.get(
                    f"/api/audio/{test_audio.name}",
                    headers={"Range": "bytes=0-499"}
                )
                self.assertEqual(res_range.status_code, 206)
                self.assertEqual(res_range.headers.get("content-range"), f"bytes 0-499/{len(dummy_data)}")
                self.assertEqual(len(res_range.content), 500)
                self.assertEqual(res_range.content, dummy_data[:500])

                # 404 for non-existent file
                res_404 = self.client.get("/api/audio/non_existent_file.m4a")
                self.assertEqual(res_404.status_code, 404)

    def test_concurrent_chunk_upload_isolation_and_abort(self):
        """Verifies distinct upload_ids create isolated staging directories and abort cleans them."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_voice = Path(tmp_dir)
            with patch("server.VOICE_DIR", tmp_voice):
                # Upload Task 1 (chunk 0 of 2)
                res1 = self.client.post(
                    "/api/upload",
                    data={
                        "upload_id": "test_parallel_upl_1",
                        "chunk_index": 0,
                        "total_chunks": 2,
                        "filename": "lecture_1.m4a"
                    },
                    files={"chunk_file": ("slice_00000.part", io.BytesIO(b"CHUNK_1_PART_0"), "application/octet-stream")}
                )
                self.assertEqual(res1.status_code, 200)
                self.assertEqual(res1.json().get("status"), "chunk_received")

                # Upload Task 2 (chunk 0 of 2) in parallel
                res2 = self.client.post(
                    "/api/upload",
                    data={
                        "upload_id": "test_parallel_upl_2",
                        "chunk_index": 0,
                        "total_chunks": 2,
                        "filename": "lecture_2.m4a"
                    },
                    files={"chunk_file": ("slice_00000.part", io.BytesIO(b"CHUNK_2_PART_0"), "application/octet-stream")}
                )
                self.assertEqual(res2.status_code, 200)
                self.assertEqual(res2.json().get("status"), "chunk_received")

                # Verify both staging directories exist in isolation
                stage1 = tmp_voice / ".upload_test_parallel_upl_1"
                stage2 = tmp_voice / ".upload_test_parallel_upl_2"
                self.assertTrue(stage1.exists())
                self.assertTrue(stage2.exists())

                # Complete Task 1 (chunk 1 of 2)
                res1_done = self.client.post(
                    "/api/upload",
                    data={
                        "upload_id": "test_parallel_upl_1",
                        "chunk_index": 1,
                        "total_chunks": 2,
                        "filename": "lecture_1.m4a"
                    },
                    files={"chunk_file": ("slice_00001.part", io.BytesIO(b"CHUNK_1_PART_1"), "application/octet-stream")}
                )
                self.assertEqual(res1_done.status_code, 200)
                self.assertEqual(res1_done.json().get("status"), "complete")
                self.assertFalse(stage1.exists()) # Cleaned up on completion
                self.assertTrue((tmp_voice / "lecture_1.m4a").exists())
                self.assertEqual((tmp_voice / "lecture_1.m4a").read_bytes(), b"CHUNK_1_PART_0CHUNK_1_PART_1")

                # Abort Task 2
                res_abort = self.client.post("/api/upload/abort", data={"upload_id": "test_parallel_upl_2"})
                self.assertEqual(res_abort.status_code, 200)
                self.assertEqual(res_abort.json().get("status"), "aborted")
                self.assertFalse(stage2.exists()) # Cleaned up on abort


if __name__ == "__main__":
    unittest.main()
