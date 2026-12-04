"""Postgres job store against a real database (skipped unless V4_TEST_PG_URL points at one with sql/001 applied).
Example: docker run -d -p 127.0.0.1:55499:5432 -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=t postgres:16-alpine
         psql ... < sql/001_uzcure_v4_jobs.sql; V4_TEST_PG_URL=postgresql://postgres@127.0.0.1:55499/t python -m unittest
"""
from __future__ import annotations

import json
import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
URL = os.environ.get("V4_TEST_PG_URL")


@unittest.skipUnless(URL, "V4_TEST_PG_URL not set")
class PostgresStoreTest(unittest.TestCase):
    def test_lifecycle(self):
        from uzcure_v4.store import PostgresStore
        st = PostgresStore(URL)
        key = uuid.uuid4().hex
        base = {"request_key": key, "engine_version": "test", "created_at": "x", "instance": "me",
                "steps": [{"name": "1. ASSESS", "status": "running", "seconds": None}]}
        a, b = uuid.uuid4().hex, uuid.uuid4().hex
        st.save({**base, "id": a, "status": "running"})
        st.save({**base, "id": b, "status": "done", "release": {"state": "DOCTOR_REVIEW", "reasons": []},
                 "plan": {"big": "x" * 50000}})
        self.assertEqual(st.get_status(a)["status"], "running")
        self.assertLess(len(json.dumps(st.get_status(b))), 2000)
        self.assertEqual(st.find_done(key)["id"], b)
        other = uuid.uuid4().hex
        st.save({**base, "id": other, "status": "running", "instance": "other-live-instance"})
        self.assertGreaterEqual(st.recover_stale("me"), 1)
        self.assertEqual(st.get(other)["status"], "running")  # another instance's job is left alone
        self.assertEqual(st.get(a)["error"]["code"], "SERVICE_RESTARTED")
        self.assertEqual(st.recover_stale("me"), 0)
        self.assertIsNone(st.get("missing-" + key))
