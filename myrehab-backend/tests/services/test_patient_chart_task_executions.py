"""Clinician Patient 360 must expose exact, tenancy-safe task execution facts."""

from datetime import date, datetime, timezone

import pytest

from app.db.database import Base, SessionLocal, engine
from app.models.daily_task import DailyTask
from app.models.patient import Patient

from tests.support import ensure_plan_exercise, ensure_referenced_rows

# Postgres-only, and marked so the SQLite gate deselects it.
#
# It builds DailyTask rows across two clinics to prove data does not leak between them.
# create_all_sqlite_safe omits 25 of the 185 tables — those whose PostgreSQL-only
# column types have no SQLite variant — so on SQLite the referenced table does
# not exist and the assertion could never be checked against it.
pytestmark = pytest.mark.integration
from app.models.rehab_plan import RehabPlan
from app.services.patient_chart_service import build_patient_chart
from tests.conftest_sqlite_helper import create_all_sqlite_safe


@pytest.fixture()
def db():
    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def test_chart_reports_actual_dose_and_durable_recording_source_without_cross_clinic_leak(db):
    ensure_referenced_rows(db, clinic_id=91, user_id=99101)
    patient = Patient(user_id=99101, clinic_id=91, enrollment_status="active")
    ensure_referenced_rows(db, clinic_id=92, user_id=99102)
    other_patient = Patient(user_id=99102, clinic_id=92, enrollment_status="active")
    db.add_all([patient, other_patient])
    db.flush()

    plan = RehabPlan(patient_id=patient.id, clinic_id=91, status="active", diagnosis="Dx")
    other_plan = RehabPlan(
        patient_id=other_patient.id, clinic_id=92, status="active", diagnosis="Dx"
    )
    db.add_all([plan, other_plan])
    db.flush()

    completed_at = datetime(2026, 8, 17, 10, 30, tzinfo=timezone.utc)
    db.add_all(
        [
            DailyTask(
                patient_id=patient.id,
                plan_id=plan.id,
                plan_exercise_id=ensure_plan_exercise(db, plan_id=plan.id, clinic_id=91),
                clinic_id=91,
                scheduled_date=date(2026, 8, 17),
                exercise_name="Registry exercise",
                status="completed",
                prescribed_sets=3,
                prescribed_reps=10,
                completed_sets=2,
                completed_reps=8,
                pain_level_before=2,
                pain_level_after=3,
                difficulty_rating=2,
                completed_at=completed_at,
                offline_completed=True,
            ),
            DailyTask(
                patient_id=other_patient.id,
                plan_id=other_plan.id,
                plan_exercise_id=ensure_plan_exercise(db, plan_id=other_plan.id, clinic_id=92),
                clinic_id=92,
                scheduled_date=date(2026, 8, 17),
                exercise_name="Other clinic exercise",
                status="completed",
                prescribed_duration_minutes=20,
                completed_duration_minutes=18,
                completed_at=completed_at,
            ),
        ]
    )
    db.commit()

    chart = build_patient_chart(db, patient, 91, lang="en")

    assert len(chart.recent_task_executions) == 1
    execution = chart.recent_task_executions[0]
    assert execution.exercise_name == "Registry exercise"
    assert execution.prescribed_sets == 3
    assert execution.prescribed_reps == 10
    assert execution.completed_sets == 2
    assert execution.completed_reps == 8
    assert execution.completed_duration_minutes is None
    assert execution.recording_source == "offline_patient"
    # SQLite drops timezone metadata; PostgreSQL preserves it. The instant's
    # clock value must survive either production-parity backend.
    # Compare the INSTANT, not a relabelled wall-clock reading.
    #
    # This asserted `completed_at.replace(tzinfo=timezone.utc) == completed_at`.
    # `.replace()` overwrites the offset instead of converting: Postgres returns
    # this column tz-aware, so a value stored as 10:30 UTC comes back as
    # 15:30+05:00 — the same instant — and relabelling 15:30 as UTC makes it a
    # different one. It only looked correct on SQLite, where the driver returns a
    # naive datetime, and in a UTC CI runner where the offset is zero. It failed
    # here at +05:00, the product's own timezone.
    #
    # An assertion that silently rewrites a timezone is exactly what would hide a
    # real offset bug, so it compares instants now.
    assert execution.completed_at.tzinfo is not None, "expected a tz-aware timestamp"
    assert execution.completed_at.astimezone(timezone.utc) == completed_at
