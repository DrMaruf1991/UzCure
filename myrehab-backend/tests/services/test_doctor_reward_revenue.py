"""Real-DB test for the doctor reward-revenue source used by /doctor/revenue-overview.

`doctor_eligible_reward_amounts` is the single source of the "what counts as the
doctor's revenue" rule. These tests pin, against a real query, that it:
  * counts only eligible + adjustment rows (excluded/ineligible drop out),
  * is strictly scoped to the (doctor_id, clinic_id) pair,
so the revenue dashboard can never over- or cross-report earnings.
"""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.db.database import Base, SessionLocal, engine
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.services.doctor_rewards_service import (
    _insert_ledger_row,
    doctor_eligible_reward_amounts,
)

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
    """Two clinics, two doctors and a patient — the rows these ledger entries
    point at.

    doctor_reward_ledger has NOT NULL foreign keys to clinics, users and
    patients. This test used hardcoded ids (clinics 1 and 2, doctors 9901/9902,
    patient 100) that existed in no table, which only worked because SQLite
    leaves foreign keys unenforced by default; on Postgres every insert raised
    ForeignKeyViolation.

    Two clinics are needed because the test's whole point is that another
    clinic's rows must not leak into this doctor's total.
    """
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        c1 = Clinic(name="Reward Rev Clinic A", slug="reward-rev-clinic-a")
        c2 = Clinic(name="Reward Rev Clinic B", slug="reward-rev-clinic-b")
        db.add_all([c1, c2])
        db.flush()
        doc, other = User(role="doctor"), User(role="doctor")
        db.add_all([doc, other])
        db.flush()
        patient = Patient(clinic_id=c1.id)
        db.add(patient)
        db.commit()
        ids = {
            "clinic_a": c1.id,
            "clinic_b": c2.id,
            "doctor": doc.id,
            "other_doctor": other.id,
            "patient": patient.id,
        }
    finally:
        db.close()

    yield ids

    db = SessionLocal()
    try:
        db.query(DoctorRewardLedger).filter(
            DoctorRewardLedger.clinic_id.in_([ids["clinic_a"], ids["clinic_b"]])
        ).delete(synchronize_session=False)
        db.query(Patient).filter(Patient.id == ids["patient"]).delete(synchronize_session=False)
        db.query(User).filter(
            User.id.in_([ids["doctor"], ids["other_doctor"]])
        ).delete(synchronize_session=False)
        db.query(Clinic).filter(
            Clinic.id.in_([ids["clinic_a"], ids["clinic_b"]])
        ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


_PERIOD = datetime(2026, 3, 1, tzinfo=timezone.utc)


def _row(idem, *, doctor_id, clinic_id, amount, eligibility, patient_id):
    return dict(
        clinic_id=clinic_id,
        doctor_id=doctor_id,
        patient_id=patient_id,
        subscription_id=5,
        subscription_reference="ref",
        subscription_member_id=None,
        subscription_period_start=_PERIOD,
        subscription_period_end=_PERIOD,
        gross_subscription_amount=Decimal("100.00"),
        net_eligible=Decimal("100.00"),
        allocated_patient_revenue=Decimal("100.00"),
        currency="UZS",
        reward_rate=Decimal("0.33"),
        calculated_reward_amount=amount,
        points_awarded=0,
        plan_type="individual",
        event_type="payment",
        eligibility_status=eligibility,
        compliance_status="passed",
        payout_status="pending",
        excluded_reason=None,
        calculation_basis="b",
        calculation_reason="r",
        idempotency_key=idem,
    )


def _cleanup(db, ids):
    db.query(DoctorRewardLedger).filter(
        DoctorRewardLedger.doctor_id.in_([ids["doctor"], ids["other_doctor"]])
    ).delete(synchronize_session=False)
    db.commit()


def test_eligible_reward_amounts_filters_status_and_scopes_doctor_clinic(reward_parents):
    ids = reward_parents
    doc, other = ids["doctor"], ids["other_doctor"]
    a, b, pid = ids["clinic_a"], ids["clinic_b"], ids["patient"]
    db = SessionLocal()
    try:
        _cleanup(db, ids)
        # this doctor, clinic A: eligible 33 + adjustment 7 = 40 should count.
        _insert_ledger_row(db, **_row("rev-elig", doctor_id=doc, clinic_id=a, patient_id=pid,
                                      amount=Decimal("33.00"), eligibility="eligible"))
        _insert_ledger_row(db, **_row("rev-adj", doctor_id=doc, clinic_id=a, patient_id=pid,
                                      amount=Decimal("7.00"), eligibility="adjustment"))
        # excluded row must NOT count.
        _insert_ledger_row(db, **_row("rev-excl", doctor_id=doc, clinic_id=a, patient_id=pid,
                                      amount=Decimal("99.00"), eligibility="excluded"))
        # other clinic / other doctor must NOT leak into this doctor + clinic A.
        _insert_ledger_row(db, **_row("rev-otherclinic", doctor_id=doc, clinic_id=b, patient_id=pid,
                                      amount=Decimal("50.00"), eligibility="eligible"))
        _insert_ledger_row(db, **_row("rev-otherdoc", doctor_id=other, clinic_id=a, patient_id=pid,
                                      amount=Decimal("50.00"), eligibility="eligible"))
        db.commit()

        amounts = doctor_eligible_reward_amounts(db, doctor_user_id=doc, clinic_id=a)

        assert len(amounts) == 2  # eligible + adjustment only
        assert sum((a2 for _, a2 in amounts), start=Decimal("0")) == Decimal("40.00")
    finally:
        _cleanup(db, ids)
        db.close()


def test_eligible_reward_amounts_empty_when_no_rows(reward_parents):
    ids = reward_parents
    db = SessionLocal()
    try:
        _cleanup(db, ids)
        assert doctor_eligible_reward_amounts(
            db, doctor_user_id=ids["doctor"], clinic_id=ids["clinic_a"]
        ) == []
    finally:
        db.close()
