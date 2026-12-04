"""RC-033 (fixed by v1217; was a strict xfail found by RC-029 ISOLATED-PG runs).

v106_multi_tenancy added `daily_logs.clinic_id` with server_default '1' and an FK
to clinics; the DailyLog ORM model has no clinic_id, so every check-in day row is
stamped clinic 1 whatever the patient's clinic -- and in a database without
clinic 1 every check-in fails on the FK (daily_logs_clinic_id_fkey). The same
v106 loop gave the default to other core tables. Strict xfail: it turns into a
failure the moment the drift is corrected, so the fix cannot go unnoticed.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL or os.environ.get("TEST_SCHEMA_SOURCE") != "migrated",
    reason="requires the migrated PostgreSQL schema",
)


def test_a_daily_log_carries_its_patients_clinic():
    from app.models.clinic import Clinic
    from app.models.daily_log import DailyLog
    from app.models.patient import Patient
    from app.models.user import User

    engine = create_engine(TEST_URL, future=True)
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            db = Session(bind=connection, join_transaction_mode="create_savepoint")
            clinics = [Clinic(name=f"Drift {i}", slug=f"drift-{i}-{uuid4().hex[:6]}", city="Tashkent", is_active=True)
                       for i in range(2)]
            db.add_all(clinics)
            db.flush()
            user = User(role="patient", is_active=True)
            db.add(user)
            db.flush()
            target = clinics[-1]
            patient = Patient(clinic_id=target.id, user_id=user.id, enrollment_status="active")
            db.add(patient)
            db.flush()
            log = DailyLog(patient_id=patient.id)
            db.add(log)
            db.flush()
            stamped = connection.execute(text("SELECT clinic_id FROM daily_logs WHERE id = :i"), {"i": log.id}).scalar()
            assert stamped == target.id
        finally:
            outer.rollback()
    engine.dispose()


def test_no_writer_can_stamp_another_clinic_and_the_default_is_gone():
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.user import User

    engine = create_engine(TEST_URL, future=True)
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            column = connection.execute(text(
                "SELECT column_default, is_nullable FROM information_schema.columns "
                "WHERE table_name='daily_logs' AND column_name='clinic_id'")).one()
            assert column == (None, "NO")
            db = Session(bind=connection, join_transaction_mode="create_savepoint")
            clinics = [Clinic(name=f"Raw {i}", slug=f"raw-{i}-{uuid4().hex[:6]}", city="Tashkent", is_active=True)
                       for i in range(2)]
            db.add_all(clinics)
            db.flush()
            user = User(role="patient", is_active=True)
            db.add(user)
            db.flush()
            patient = Patient(clinic_id=clinics[1].id, user_id=user.id, enrollment_status="active")
            db.add(patient)
            db.flush()
            stamped = connection.execute(text(
                "INSERT INTO daily_logs (patient_id, clinic_id, log_date) VALUES (:p, :c, CURRENT_DATE) RETURNING clinic_id"
            ), {"p": patient.id, "c": clinics[0].id}).scalar()
            assert stamped == clinics[1].id
        finally:
            outer.rollback()
    engine.dispose()
