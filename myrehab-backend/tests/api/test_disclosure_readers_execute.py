"""Every supported scope must actually READ, not merely be listed.

`SUPPORTED_SCOPES` is derived from the `_READERS` dict, so a scope appears
"supported" the moment a function is registered for it -- whether or not that
function works. The existing suite asserts membership and asserts that an
UNsupported scope is refused; neither executes a reader against a row.

That leaves the failure mode this path can least afford: a reader that raises
at disclosure time. The caller is another hospital, mid-handover, holding a
valid grant; a 500 there is indistinguishable from "UzCure is down" and the
clinician has no way to tell whether the record exists.

So this runs all six readers over real rows and asserts the shape each returns.
A renamed or removed model column fails here instead of in production.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_disclosure_readers.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.exchange_governance import (
    SCOPE_ALLERGIES,
    SCOPE_DIAGNOSES,
    SCOPE_LABS,
    SCOPE_MEDICATIONS,
    SCOPE_OUTCOMES,
    SCOPE_REHAB_PLAN,
)
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.rehab_plan import RehabPlan
from app.models.rehab_progress import RehabProgress
from app.services.disclosure_read import SUPPORTED_SCOPES, read_scope

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)
TABLES = [
    Patient.__table__,
    # Patient cascades to its enrollment events on flush; without this table
    # the fixture fails inside SQLAlchemy rather than in anything under test.
    PatientEnrollmentEvent.__table__,
    PatientMedication.__table__,
    PatientAllergy.__table__,
    PatientLabResult.__table__,
    RehabPlan.__table__,
    RehabProgress.__table__,
]

PATIENT = 4242


def setup_function():
    drop_tables(engine, TABLES)
    create_tables(engine, TABLES)


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def populated(db):
    db.add(Patient(id=PATIENT, clinic_id=1, diagnosis="post-stroke hemiparesis"))
    db.add(
        PatientMedication(
            patient_id=PATIENT,
            # Both are set on purpose: drug_name is the NOT NULL plaintext
            # column, medication_name is encrypted at rest, and the reader
            # prefers the encrypted one. Populating only one would not prove
            # which the disclosure actually carries.
            drug_name="Baclofen",
            medication_name="Baclofen",
            dose="10 mg",
            frequency="TID",
            route="oral",
            is_active=True,
        )
    )
    db.add(
        PatientAllergy(
            patient_id=PATIENT, allergen="penicillin", allergy_type="drug", severity="severe"
        )
    )
    db.add(
        PatientLabResult(
            patient_id=PATIENT,
            test_name="CRP",
            loinc_code="1988-5",
            value=12.4,
            unit="mg/L",
            is_abnormal=True,
            collected_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
        )
    )
    db.add(RehabPlan(patient_id=PATIENT, status="active", diagnosis="post-stroke hemiparesis"))
    db.add(
        RehabProgress(
            patient_id=PATIENT,
            current_day=5,
            current_phase="acute",
            plan_start_date=date(2026, 2, 24),
        )
    )
    db.flush()
    return db


@pytest.mark.parametrize("scope", sorted(SUPPORTED_SCOPES))
def test_every_supported_scope_actually_reads(populated, scope):
    """Executed, not just registered. Each reader must return real rows."""
    rows = read_scope(populated, patient_id=PATIENT, scope=scope)
    assert isinstance(rows, list)
    assert rows, (
        f"scope {scope!r} is advertised as supported but returned nothing for a patient who has one"
    )
    assert all(isinstance(r, dict) for r in rows)
    assert all(r for r in rows), f"scope {scope!r} returned an empty record"


def test_readers_carry_the_fields_a_receiving_clinician_needs(populated):
    """Shape, not just non-emptiness.

    A disclosure that arrives without the value, the unit, or the abnormal flag
    is not a lab result -- it is a row count. Pinned per scope so a reader
    cannot quietly stop carrying a field.
    """
    med = read_scope(populated, patient_id=PATIENT, scope=SCOPE_MEDICATIONS)[0]
    assert med["name"] == "Baclofen" and med["dose"] == "10 mg" and med["is_active"] is True

    alg = read_scope(populated, patient_id=PATIENT, scope=SCOPE_ALLERGIES)[0]
    assert alg["allergen"] == "penicillin" and alg["severity"] == "severe"

    lab = read_scope(populated, patient_id=PATIENT, scope=SCOPE_LABS)[0]
    assert lab["test_name"] == "CRP" and lab["unit"] == "mg/L"
    # Carried because a bare number cannot tell the receiving clinician whether
    # the originating lab flagged it.
    assert lab["is_abnormal"] is True
    assert lab["collected_at"].startswith("2026-03-01")

    dx = read_scope(populated, patient_id=PATIENT, scope=SCOPE_DIAGNOSES)[0]
    assert dx["diagnosis"] == "post-stroke hemiparesis"

    plan = read_scope(populated, patient_id=PATIENT, scope=SCOPE_REHAB_PLAN)[0]
    assert plan["status"] == "active"

    out = read_scope(populated, patient_id=PATIENT, scope=SCOPE_OUTCOMES)[0]
    assert out["current_day"] == 5 and out["current_phase"] == "acute"


@pytest.mark.parametrize("scope", sorted(SUPPORTED_SCOPES))
def test_a_patient_with_no_records_reads_empty_not_error(db, scope):
    """An authorised read of a category the patient genuinely has nothing in
    returns [] -- which is a true statement here, unlike the [] this module
    refuses to invent for an unsupported scope."""
    db.add(Patient(id=PATIENT, clinic_id=1))
    db.flush()
    assert read_scope(db, patient_id=PATIENT, scope=scope) == []
