"""A patient's second plan must not claim to be their first.

`version_number` was the literal `1.0` inside the delivery INSERT, so every plan
a patient ever received was v1.0. `plan_approval` renders "Plan {id} (v{version})"
and the doctor's plan view shows it, so two plans a month apart were
indistinguishable by version -- and "which version is this patient on" had no
answer in the data. `plan_lineage` has no writers either, so version was the only
remaining signal and it was constant.

`RehabPlan.create_new_version` already defines the convention (+0.1); the
delivery path now follows it instead of asserting a constant.
"""

from __future__ import annotations

import inspect

from app.features.plan_generation.infrastructure import plan_writer


import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.models.rehab_plan import RehabPlan
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient import Patient
from app.models.clinic import Clinic
from app.models.user import User
from tests.fixture_schema import create_tables

# Patient loads its enrollment events with selectin; the fixture must include
# the ORM's real dependency when ensure_patient_row reads an existing patient.
_TABLES = [Clinic.__table__, User.__table__, Patient.__table__,
           PatientEnrollmentEvent.__table__, RehabPlan.__table__]


@pytest.fixture
def db():
    create_tables(engine, _TABLES)
    s = SessionLocal()
    s.query(RehabPlan).delete()
    s.commit()
    try:
        yield s
    finally:
        s.query(RehabPlan).delete()
        s.commit()
        s.close()


def _plan(db, *, patient_id=1, clinic_id=1, version):
    from tests.support import ensure_patient_row

    # rehab_plans carries real foreign keys to patients, clinics and users.
    # The ids here are literals the test chose; on Postgres they must name rows
    # that exist, and the tests deliberately use more than one clinic so the
    # per-clinic version counter can be proved to be per-clinic.
    ensure_patient_row(db, patient_id=patient_id, clinic_id=clinic_id, doctor_id=1)
    db.add(
        RehabPlan(
            patient_id=patient_id,
            clinic_id=clinic_id,
            doctor_id=1,
            diagnosis="d",
            version_number=version,
            is_current_version=False,
            status="delivered",
        )
    )
    db.commit()


def test_a_first_plan_is_version_one(db):
    assert SqlPlanWriter(db)._next_version(patient_id=1, clinic_id=1) == 1.0


def test_the_second_plan_is_not_also_version_one(db):
    _plan(db, version=1.0)
    assert SqlPlanWriter(db)._next_version(patient_id=1, clinic_id=1) == 1.1


def test_versions_keep_climbing(db):
    _plan(db, version=1.0)
    _plan(db, version=1.1)
    assert SqlPlanWriter(db)._next_version(patient_id=1, clinic_id=1) == 1.2


def test_it_counts_from_the_highest_not_the_latest_row(db):
    """An out-of-order row must not hand back a version already in use."""
    _plan(db, version=1.2)
    _plan(db, version=1.0)
    assert SqlPlanWriter(db)._next_version(patient_id=1, clinic_id=1) == 1.3


def test_another_patient_does_not_advance_this_ones_version(db):
    _plan(db, patient_id=99, version=4.0)
    assert SqlPlanWriter(db)._next_version(patient_id=1, clinic_id=1) == 1.0


def test_another_clinic_does_not_advance_it_either(db):
    _plan(db, clinic_id=99, version=4.0)
    assert SqlPlanWriter(db)._next_version(patient_id=1, clinic_id=1) == 1.0
