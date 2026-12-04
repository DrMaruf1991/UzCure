"""E5 / v979-v982: the legacy alerts survive upgrade and downgrade, and only v982's own resolutions are undone.

v979/v980 copy alerts into notifications (reference_type='alert_legacy'), v981 drops alerts, v982
auto-resolves stale ones. Before the fix:
  * v982's downgrade un-resolved EVERY alert_legacy row without a resolver, including alerts that
    were resolved in the legacy table, and cleared their read_at;
  * v981's downgrade recreated an empty bare table, then v979's downgrade deleted the notifications:
    a downgrade through v979 destroyed every legacy alert.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    deploy_role_database,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

_ALERT_COLUMNS = (
    "id, patient_id, type, severity, message, is_resolved, created_at, "
    "acknowledged_at, acknowledged_by, resolved_at, resolved_by"
)


def _rows(url: str, sql: str):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return [tuple(r) for r in conn.execute(text(sql)).all()]
    finally:
        engine.dispose()


def test_legacy_alerts_round_trip_through_v979_v982():
    with deploy_role_database("o47alerts") as db:
        alembic_as_owner(db, "upgrade", "v978_notification_ack_resolve")
        engine = create_engine(db.superuser_url)
        try:
            with engine.begin() as conn:
                conn.execute(text("INSERT INTO clinics (id, name, slug) VALUES (7701, 'C', 'c-7701')"))
                conn.execute(text(
                    "INSERT INTO users (id, role, is_active, phone_verified, created_at, updated_at) "
                    "VALUES (7701, 'doctor', true, true, now(), now()), "
                    "(7702, 'patient', true, true, now(), now())"))
                conn.execute(text(
                    "INSERT INTO patients (id, clinic_id, user_id, enrollment_status) "
                    "VALUES (7701, 7701, 7702, 'active')"))
                conn.execute(text(
                    "INSERT INTO doctor_patient (doctor_id, patient_id, clinic_id, status, created_at) "
                    "VALUES (7701, 7701, 7701, 'active', now())"))
                conn.execute(text(
                    "INSERT INTO alerts (id, patient_id, clinic_id, type, severity, message, is_resolved, "
                    "created_at, acknowledged_at, acknowledged_by, resolved_at, resolved_by) VALUES "
                    "(501, 7701, 7701, 'pain_spike', 'critical', 'Pain 9/10 after session', false, "
                    " now() - interval '2 days', now() - interval '1 day', 7701, NULL, NULL), "
                    "(502, 7701, 7701, 'missed_task', 'medium', 'Missed three days', true, "
                    " now() - interval '3 days', NULL, NULL, now() - interval '2 days', NULL), "
                    "(503, 7701, 7701, 'missed_task', 'low', 'Missed one day', false, "
                    " now() - interval '60 days', NULL, NULL, NULL, NULL)"))
        finally:
            engine.dispose()
        before = _rows(db.superuser_url, f"SELECT {_ALERT_COLUMNS} FROM alerts ORDER BY id")

        alembic_as_owner(db, "upgrade", "v982_auto_resolve_stale_legacy")
        state = dict(_rows(db.superuser_url,
                           "SELECT reference_id, is_resolved FROM notifications "
                           "WHERE reference_type='alert_legacy'"))
        assert state == {501: False, 502: True, 503: True}  # 503 auto-resolved (60 days old)

        # v982's downgrade undoes exactly its own resolution (503), never the legacy one (502).
        alembic_as_owner(db, "downgrade", "v981_drop_alerts_table")
        state = {r[0]: r[1:] for r in _rows(db.superuser_url,
                 "SELECT reference_id, is_resolved, status, read_at IS NULL, "
                 "template_params ? 'v982_auto_resolved' FROM notifications "
                 "WHERE reference_type='alert_legacy'")}
        assert state[502][0] is True and state[502][2] is False, "a legacy resolution was undone"
        assert state[503] == (False, "queued", True, False)

        # Down through v979: every alert is back, with what v979 copied.
        alembic_as_owner(db, "downgrade", "v978_notification_ack_resolve")
        after = _rows(db.superuser_url, f"SELECT {_ALERT_COLUMNS} FROM alerts ORDER BY id")
        assert after == before
        assert _rows(db.superuser_url,
                     "SELECT count(*) FROM notifications WHERE reference_type='alert_legacy'") == [(0,)]

        # And forward again to head: the copy is made once more.
        alembic_as_owner(db, "upgrade", "v982_auto_resolve_stale_legacy")
        assert len(_rows(db.superuser_url,
                         "SELECT 1 FROM notifications WHERE reference_type='alert_legacy'")) == 3
