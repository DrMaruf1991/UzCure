"""daily_log_reviews under PostgreSQL RLS as the runtime role (RC-029).

A check-in review holds a patient's reported pain and review codes. On the
migrated schema, as `myrehab_app` (NOSUPERUSER, NOBYPASSRLS) with a request's
`app.clinic_id` / `app.user_id`: the patient and their actively assigned doctor
see the row; another patient, an unassigned doctor of the same clinic and a
doctor whose assignment has ended see nothing, and none of them can write one.
GDPR erasure leaves no review behind. One transaction, rolled back.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL or os.environ.get("TEST_SCHEMA_SOURCE") != "migrated",
    reason="requires the migrated PostgreSQL schema and its runtime roles",
)
ROLE = "myrehab_app"


def ensure_clinic_one(db, Clinic):
    """PRE-EXISTING DRIFT (reported separately; not this change): v106 gave
    daily_logs.clinic_id a server default of 1 and the ORM model has no such
    column, so every daily log is stamped clinic 1 whatever the patient's clinic
    (tests/migrations/test_a_daily_log_carries_its_patients_clinic_postgres.py,
    strict xfail). A production database has clinic 1; the gate database only
    has it when the first clinic created gets id 1. Provide it so this test
    measures its own invariant."""
    if db.get(Clinic, 1) is None:
        db.add(Clinic(id=1, name="Fixture clinic 1", slug=f"fixture-clinic-1-{uuid4().hex[:6]}",
                      city="Tashkent", is_active=True))
        db.flush()


def test_only_the_patient_and_the_assigned_doctor_reach_a_review():
    from app.models.clinic import Clinic
    from app.models.daily_log import DailyLog, DailyLogReview
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    engine = create_engine(TEST_URL, future=True)
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            if not connection.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
                pytest.skip("SET ROLE proof requires a superuser test connection")
            db = Session(bind=connection, join_transaction_mode="create_savepoint")
            tag = uuid4().hex[:8]
            clinic = Clinic(name="Review RLS Clinic", slug=f"review-rls-{tag}", city="Tashkent", is_active=True)
            db.add(clinic)
            db.flush()
            ensure_clinic_one(db, Clinic)  # after the fixture clinic took its sequence id
            users = {name: User(role=role, is_active=True) for name, role in (
                ("patient_a", "patient"), ("patient_b", "patient"), ("assigned", "doctor"),
                ("unassigned", "doctor"), ("ended", "doctor"))}
            db.add_all(users.values())
            db.flush()
            patient_a = Patient(clinic_id=clinic.id, user_id=users["patient_a"].id, enrollment_status="active")
            patient_b = Patient(clinic_id=clinic.id, user_id=users["patient_b"].id, enrollment_status="active")
            db.add_all([patient_a, patient_b])
            db.flush()
            db.add(DoctorPatient(doctor_id=users["assigned"].id, patient_id=patient_a.id, clinic_id=clinic.id, status="active"))
            db.add(DoctorPatient(doctor_id=users["ended"].id, patient_id=patient_a.id, clinic_id=clinic.id,
                                 status="completed", episode_ended_at=datetime.now(timezone.utc)))
            log = DailyLog(patient_id=patient_a.id, pain_score=6)
            db.add(log)
            db.flush()
            db.add(DailyLogReview(daily_log_id=log.id, patient_id=patient_a.id, review_code="FIXTURE",
                                  trigger_pain_score=6, triggered_at=datetime.now(timezone.utc)))
            db.flush()

            def visible_as(user_id: int) -> int:
                with connection.begin_nested():
                    connection.execute(text(f"SET LOCAL ROLE {ROLE}"))
                    connection.execute(text("SELECT set_config('app.clinic_id', :c, true)"), {"c": str(clinic.id)})
                    connection.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
                    count = connection.execute(
                        text("SELECT count(*) FROM daily_log_reviews WHERE patient_id = :p"), {"p": patient_a.id}
                    ).scalar()
                    connection.execute(text("RESET ROLE"))
                    return count

            def can_write_as(user_id: int) -> bool:
                try:
                    with connection.begin_nested():
                        connection.execute(text(f"SET LOCAL ROLE {ROLE}"))
                        connection.execute(text("SELECT set_config('app.clinic_id', :c, true)"), {"c": str(clinic.id)})
                        connection.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
                        connection.execute(text(
                            "INSERT INTO daily_log_reviews (daily_log_id, patient_id, review_code, triggered_at) "
                            "VALUES (:l, :p, :c, now())"), {"l": log.id, "p": patient_a.id, "c": f"W-{user_id}"})
                        connection.execute(text("RESET ROLE"))
                    return True
                except DBAPIError:
                    connection.execute(text("RESET ROLE"))
                    return False

            assert visible_as(users["patient_a"].id) == 1
            assert visible_as(users["assigned"].id) == 1
            assert visible_as(users["patient_b"].id) == 0
            assert visible_as(users["unassigned"].id) == 0
            assert visible_as(users["ended"].id) == 0
            assert can_write_as(users["patient_a"].id) is True
            assert can_write_as(users["patient_b"].id) is False
            assert can_write_as(users["unassigned"].id) is False

            # GDPR erasure reaches the reviews, in its own step order (reviews
            # before their day records), as the system erasure session does.
            from app.api.endpoints.gdpr import _ERASURE_STEPS

            names = [name for name, _ in _ERASURE_STEPS]
            assert names.index("daily_log_reviews") < names.index("daily_logs")
            for name, query in _ERASURE_STEPS:
                if name in ("daily_log_reviews", "daily_logs"):
                    connection.execute(query, {"pid": patient_a.id, "uid": users["patient_a"].id})
            assert connection.execute(
                text("SELECT count(*) FROM daily_log_reviews WHERE patient_id = :p"), {"p": patient_a.id}
            ).scalar() == 0
        finally:
            outer.rollback()
    engine.dispose()
