"""SQLite reproduction of C7-5 / W5-f / H2-2.1: a superseded delivery holds no plan slot.

The PostgreSQL regression (test_plan_limit_counts_only_plans_in_use.py) drives
two real deliveries and is skipped without a PostgreSQL URL. The defect is not
PostgreSQL-specific: plan_limit_service counted plans by status alone, and a
delivery supersedes the previous version by clearing is_current_version while
leaving its status `delivered`, so after two deliveries every new Generate got
409 PLAN_LIMIT_EXCEEDED. Here the same plan rows are written directly and the
enqueue route's own limit gate (routes._assert_within_plan_limit) is asked.
"""

from __future__ import annotations

import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401 - registers the mappers RehabPlan refers to
from app.features.plan_generation.api.routes import _assert_within_plan_limit
from app.features.plan_generation.domain.errors import PlanLimitExceeded
from app.models.rehab_plan import RehabPlan
from app.services.plan_limit_service import count_active_plans_for_patient
from tests.fixture_schema import create_tables

PATIENT = 990_001
CLINIC = 77


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    create_tables(engine, RehabPlan)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _plan(db, *, status: str, current: bool) -> int:
    row = RehabPlan(
        patient_id=PATIENT,
        clinic_id=CLINIC,
        doctor_id=7,
        diagnosis="Knee osteoarthritis",
        diagnosis_hash="h" * 64,
        status=status,
        is_current_version=current,
        output_language="en",
    )
    db.add(row)
    db.commit()
    return row.id


def test_two_deliveries_leave_one_slot_in_use_and_a_third_generate_is_admitted(db):
    _plan(db, status="delivered", current=False)  # superseded by the next delivery
    _plan(db, status="delivered", current=True)
    assert count_active_plans_for_patient(db, PATIENT) == 1
    _assert_within_plan_limit(db, PATIENT)  # no PlanLimitExceeded


def test_an_approved_plan_overtaken_by_a_later_delivery_holds_no_slot(db):
    _plan(db, status="approved", current=False)
    _plan(db, status="delivered", current=True)
    assert count_active_plans_for_patient(db, PATIENT) == 1


def test_plans_waiting_for_delivery_still_count(db):
    _plan(db, status="approved", current=False)
    _plan(db, status="approved", current=False)
    assert count_active_plans_for_patient(db, PATIENT) == 2
    with pytest.raises(PlanLimitExceeded):
        _assert_within_plan_limit(db, PATIENT)
