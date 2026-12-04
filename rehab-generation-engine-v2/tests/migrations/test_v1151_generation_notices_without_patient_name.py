"""v1151 removes the plaintext patient name from already stored generation notices (DC-2)."""

import json
import sys
import uuid

import pytest
from sqlalchemy import create_engine, text

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _run, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires isolated test PostgreSQL")

NAME = "Synthetic Plaintextname"


def test_stored_generation_notices_lose_the_name_and_keep_their_meaning():
    with _throwaway_migrated_db() as (url, _):
        down = _run([sys.executable, "-m", "alembic", "downgrade", "v1150_generation_records_follow_patient"], url)
        assert down.returncode == 0, down.stdout + down.stderr
        engine = create_engine(url)
        with engine.begin() as db:
            doctor = db.execute(
                text("INSERT INTO users (role, is_active, hashed_password) VALUES ('doctor', true, 'x') RETURNING id")
            ).scalar_one()
            old = {"job_id": "j1", "patient_id": 7, "patient_name": NAME}
            review = {**old, "reason": "x", "escalation_codes": [{"code": "review_requested", "count": 1}]}
            for key, kind, params in (
                ("plan_pending_ai_approval", "plan_pending_approval", old),
                ("plan_requires_review", "plan_requires_review", review),
            ):
                db.execute(
                    text(
                        "INSERT INTO notifications (user_id, notification_type, title, body, template_key, "
                        "template_params) VALUES (:u, :k, :t, :b, :key, CAST(:p AS jsonb))"
                    ),
                    {"u": doctor, "k": kind, "t": f"{NAME} - ready", "b": f"Plan for {NAME}", "key": key,
                     "p": json.dumps(params)},
                )
            db.execute(
                text(
                    "INSERT INTO notification_coalesce_queue (user_id, event_type, title, body, metadata_json) "
                    "VALUES (:u, 'plan_pending_approval', :t, :b, CAST(:m AS json))"
                ),
                {"u": doctor, "t": f"{NAME} - ready", "b": f"Plan for {NAME}",
                 "m": json.dumps({"template_key": "plan_pending_ai_approval", "template_params": old})},
            )
            # Someone else's notice is not touched.
            db.execute(
                text(
                    "INSERT INTO notifications (user_id, notification_type, title, body, template_key, "
                    "template_params) VALUES (:u, 'other', 'unrelated', 'unrelated', 'other_key', CAST(:p AS jsonb))"
                ),
                {"u": doctor, "p": json.dumps({"x": str(uuid.uuid4())})},
            )
        up = _run([sys.executable, "-m", "alembic", "upgrade", "head"], url)
        assert up.returncode == 0, up.stdout + up.stderr
        with engine.connect() as db:
            rows = db.execute(
                text(
                    "SELECT title || ' ' || body || ' ' || template_params::text FROM notifications "
                    "WHERE template_key <> 'other_key' UNION ALL "
                    "SELECT title || ' ' || body || ' ' || metadata_json::text FROM notification_coalesce_queue"
                )
            ).scalars().all()
            untouched = db.execute(text("SELECT title FROM notifications WHERE template_key='other_key'")).scalar_one()
            params = db.execute(
                text("SELECT template_params FROM notifications WHERE template_key='plan_requires_review'")
            ).scalar_one()
        engine.dispose()
        assert len(rows) == 3
        for row in rows:
            assert "Plaintextname" not in row, row
        assert any("Rehabilitation plan ready for review" in r for r in rows)
        assert params["job_id"] == "j1" and params["patient_id"] == 7
        assert params["escalation_codes"] == [{"code": "review_requested", "count": 1}]
        assert untouched == "unrelated"
