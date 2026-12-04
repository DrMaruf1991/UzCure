"""W6-3 / v1184: notices stored before the fix lose the plaintext name, on PostgreSQL."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    deploy_role_database,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

NAME = "Kamola Rashidova"


def test_v1184_removes_the_stored_name_everywhere_it_was_written():
    with deploy_role_database("o47v1184") as db:
        alembic_as_owner(db, "upgrade", "v1183_plan_job_queued_notify")
        engine = create_engine(db.superuser_url)
        try:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO users (id, role, is_active, phone_verified, created_at, updated_at) "
                    "VALUES (61, 'doctor', true, true, now(), now())"))
                conn.execute(text(
                    "INSERT INTO notifications (id, user_id, title, body, notification_type, template_key, "
                    "template_params) VALUES "
                    "(1, 61, :t, 'Alert type: pain. Please review.', 'alert', 'patient_alert_doctor', "
                    " CAST(:p1 AS jsonb)), "
                    "(2, 61, :t, 'literal', 'alert', NULL, CAST(:p2 AS jsonb))"),
                    {"t": f"Patient alert: {NAME}",
                     "p1": json.dumps({"patient_name": NAME, "alert_type": "pain", "patient_id": 5}),
                     "p2": json.dumps({"patient_name": NAME})})
                conn.execute(text(
                    "INSERT INTO notification_coalesce_queue (user_id, event_type, title, body, metadata_json) "
                    "VALUES (61, 'patient_alert', :t, 'b', CAST(:m AS json))"),
                    {"t": f"Patient alert: {NAME}", "m": json.dumps({
                        "template_key": "patient_alert_doctor",
                        "template_params": {"patient_name": NAME, "alert_type": "pain"}})})
        finally:
            engine.dispose()

        alembic_as_owner(db, "upgrade", "v1184_notices_without_patient_name")
        engine = create_engine(db.superuser_url)
        try:
            with engine.connect() as conn:
                rows = {r.id: r for r in conn.execute(text(
                    "SELECT id, title, body, template_params, patient_id FROM notifications")).all()}
                queued = conn.execute(text(
                    "SELECT title, metadata_json FROM notification_coalesce_queue")).one()
                everything = conn.execute(text(
                    "SELECT string_agg(t::text, ' ') FROM ("
                    "SELECT template_params::text || title || body AS t FROM notifications UNION ALL "
                    "SELECT metadata_json::text || title FROM notification_coalesce_queue) x")).scalar()
        finally:
            engine.dispose()
        assert NAME not in everything
        assert rows[1].title == "Patient alert: Patient"
        assert rows[1].template_params == {"alert_type": "pain", "patient_id": 5}
        assert rows[1].patient_id is None  # patient 5 does not exist: the FK is never violated
        assert rows[2].template_params == {}
        assert queued.title == "Patient alert: Patient"
        assert queued.metadata_json["template_params"] == {"alert_type": "pain"}
