"""Concurrency idempotency for doctor-reward ledger writes.

Root cause guarded against: the reward processors do check-then-insert
(`_existing_ledger` -> `_insert_ledger_row`). Two at-least-once payment-webhook
deliveries of the SAME subscription event can both pass the existence check and
both insert. The unique constraint on idempotency_key guarantees no double-credit
(only one row is ever written), but without explicit handling the loser would
surface an unhandled IntegrityError (HTTP 500) instead of an idempotent success.

`_insert_ledger_row` now flushes inside a SAVEPOINT and, on the unique-constraint
conflict, re-fetches and returns the row the winner wrote. These tests pin that.
"""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.db.database import Base, SessionLocal, engine
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.services.doctor_rewards_service import _insert_ledger_row

# No DDL here on purpose.
#
# This module used to call DoctorRewardLedger.__table__.create() at import time.
# pytest imports test modules during COLLECTION, before any fixture, so it ran
# against whatever the database happened to contain -- and on a clean database it
# failed, because this table's foreign keys point at tables that did not exist
# yet. A collection error is fatal, so this module and its sibling stopped the
# ENTIRE backend suite from running against a fresh Postgres.
#
# `_pg_build_schema` (conftest, session-scoped, autouse) creates every table in
# dependency order before any test body runs, which is the only point at which
# this module needs the table.


@pytest.fixture(autouse=True)
def _schema():
    """Create this module's schema instead of inheriting another file's.

    These modules used to run DoctorRewardLedger.__table__.create() at import
    time. That was removed because it aborted collection on a clean Postgres
    database, but nothing replaced it for SQLite: _pg_build_schema in conftest
    returns early when TEST_DATABASE_URL is unset, so on SQLite these files had
    no schema of their own and worked only when some earlier file in the run had
    already built one. Running `pytest tests/services` alone therefore failed
    with "no such table", while the full gate passed by ordering luck.

    An order-dependent test is not a passing test.
    """
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def reward_parents():
    """The clinic, doctor and patient this ledger row points at.

    doctor_reward_ledger has NOT NULL foreign keys to clinics, users and
    patients. This test used hardcoded ids that existed in no table, which only
    worked because SQLite leaves foreign keys unenforced by default; on Postgres
    every insert raised ForeignKeyViolation.
    """
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Reward Idem Clinic", slug="reward-idem-clinic")
        db.add(clinic)
        db.flush()
        doctor = User(role="doctor")
        db.add(doctor)
        db.flush()
        patient = Patient(clinic_id=clinic.id)
        db.add(patient)
        db.commit()
        ids = {"clinic_id": clinic.id, "doctor_id": doctor.id, "patient_id": patient.id}
    finally:
        db.close()

    yield ids

    db = SessionLocal()
    try:
        db.query(DoctorRewardLedger).filter(
            DoctorRewardLedger.clinic_id == ids["clinic_id"]
        ).delete(synchronize_session=False)
        db.query(Patient).filter(Patient.id == ids["patient_id"]).delete(synchronize_session=False)
        db.query(User).filter(User.id == ids["doctor_id"]).delete(synchronize_session=False)
        db.query(Clinic).filter(Clinic.id == ids["clinic_id"]).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _kwargs(idem: str, parents: dict):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return dict(
        clinic_id=parents["clinic_id"],
        doctor_id=parents["doctor_id"],
        patient_id=parents["patient_id"],
        subscription_id=5,
        subscription_reference="sub-ref",
        subscription_member_id=None,
        subscription_period_start=now,
        subscription_period_end=now,
        gross_subscription_amount=Decimal("100.00"),
        net_eligible=Decimal("100.00"),
        allocated_patient_revenue=Decimal("100.00"),
        currency="UZS",
        reward_rate=Decimal("0.33"),
        calculated_reward_amount=Decimal("33.00"),
        points_awarded=33,
        plan_type="individual",
        event_type="payment",
        eligibility_status="eligible",
        compliance_status="passed",
        payout_status="pending",
        excluded_reason=None,
        calculation_basis="basis",
        calculation_reason="reason",
        idempotency_key=idem,
    )


def test_duplicate_insert_returns_existing_row_not_integrity_error(reward_parents):
    db = SessionLocal()
    idem = "idem-dup-test-key-001"
    try:
        first = _insert_ledger_row(db, **_kwargs(idem, reward_parents))
        # Second insert with the SAME idempotency key (the racing duplicate).
        second = _insert_ledger_row(db, **_kwargs(idem, reward_parents))

        # Idempotent: the duplicate returns the winner's row, no exception.
        assert second.id == first.id

        # Exactly one row persisted for this key — no double-credit.
        count = (
            db.query(DoctorRewardLedger)
            .filter(DoctorRewardLedger.idempotency_key == idem)
            .count()
        )
        assert count == 1
    finally:
        db.query(DoctorRewardLedger).filter(
            DoctorRewardLedger.idempotency_key == idem
        ).delete()
        db.commit()
        db.close()
