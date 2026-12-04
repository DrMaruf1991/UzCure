"""DailyTask tenancy filter is strict — NULL clinic_id rows must not leak.

Before fix #6 the filter was `(DailyTask.clinic_id == clinic_id) | (clinic_id IS NULL)`,
which surfaced orphan NULL rows to every clinic query. The strict filter shipped
with `app/scripts/backfill_daily_task_clinic_id.py` repairing existing NULL rows
ahead of deploy.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_daily_task_strict_clinic.db")
os.environ.setdefault("ENVIRONMENT", "test")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.api.endpoints.patient_progress_tracking import _clinic_filter
from app.models.clinic import Clinic
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.sync_version import SyncVersion
from app.models.user import User
from app.core.clinic_time import clinic_today
from app.services.task_service import TaskExecutionBlocked, complete_task, skip_task, start_task


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)


TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    RehabPlan.__table__,
    PlanExercise.__table__,
    DailyTask.__table__,
    SyncVersion.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _seed():
    db = TestingSessionLocal()
    clinic = Clinic(name="A", slug="a", address="x", is_active=True)
    db.add(clinic)
    db.flush()
    user = User(role="patient", is_active=True, phone="+998900000123", full_name="P")
    db.add(user)
    db.flush()
    patient = Patient(clinic_id=clinic.id, user_id=user.id, enrollment_status="active")
    db.add(patient)
    db.flush()
    plan = RehabPlan(
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="active",
        diagnosis="test diagnosis",
        duration_weeks=4,
        output_language="en",
    )
    db.add(plan)
    db.flush()
    plan_ex = PlanExercise(
        plan_id=plan.id,
        exercise_id="ex-1",
        exercise_name="test exercise",
    )
    db.add(plan_ex)
    db.commit()
    return db, clinic, patient, plan, plan_ex


def _seed_task(db, patient, plan, plan_ex, clinic_id):
    task = DailyTask(
        patient_id=patient.id,
        plan_id=plan.id,
        plan_exercise_id=plan_ex.id,
        clinic_id=clinic_id,
        # clinic_today(), not date.today(): the guard this file exercises compares
        # against the CLINIC timezone (Asia/Tashkent, UTC+5). Seeding with the
        # server date made every execution test fail between 19:00 and 24:00 UTC,
        # when the clinic day has already rolled over and the task is "yesterday".
        # The same mistake is recorded and already fixed in
        # tests/features/api_health/test_journey_doctor_patient.py.
        scheduled_date=clinic_today(),
        status="pending",
        exercise_name="test",
    )
    db.add(task)
    db.commit()
    return task


import pytest
from types import SimpleNamespace
from fastapi import HTTPException

from app.api.endpoints import caregivers as caregiver_endpoints
from app.api.endpoints import patient_exercises as patient_exercise_endpoints
from app.api.endpoints import sync as sync_endpoints
from app.api.endpoints import sessions as session_endpoints
from app.schemas.responses import CaregiverTaskLogRequest


def test_strict_clinic_filter_excludes_other_clinic_rows():
    db, clinic_a, patient_a, plan_a, plan_ex = _seed()
    try:
        clinic_b = Clinic(name="B", slug="b", address="y", is_active=True)
        db.add(clinic_b)
        db.commit()

        own = _seed_task(db, patient_a, plan_a, plan_ex, clinic_id=clinic_a.id)
        foreign = _seed_task(db, patient_a, plan_a, plan_ex, clinic_id=clinic_b.id)

        rows = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_a.id,
                _clinic_filter(clinic_a.id),
            )
            .all()
        )

        ids = {r.id for r in rows}
        assert own.id in ids
        assert foreign.id not in ids
    finally:
        db.close()


def test_future_task_cannot_be_started_through_canonical_service():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = DailyTask(
            patient_id=patient.id,
            plan_id=plan.id,
            plan_exercise_id=plan_ex.id,
            clinic_id=clinic.id,
            scheduled_date=clinic_today() + timedelta(days=1),
            status="pending",
            exercise_name="future exercise",
        )
        db.add(task)
        db.commit()

        with pytest.raises(TaskExecutionBlocked, match="scheduled for today"):
            start_task(db, task.id, patient.id)

        db.refresh(task)
        assert task.started_at is None
        assert task.status == "pending"
    finally:
        db.close()


def test_future_task_cannot_be_skipped_through_canonical_service():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = DailyTask(
            patient_id=patient.id,
            plan_id=plan.id,
            plan_exercise_id=plan_ex.id,
            clinic_id=clinic.id,
            scheduled_date=clinic_today() + timedelta(days=1),
            status="pending",
            exercise_name="future exercise",
        )
        db.add(task)
        db.commit()

        with pytest.raises(TaskExecutionBlocked, match="scheduled for today"):
            skip_task(db, task.id, patient.id, reason="Not today")

        db.refresh(task)
        assert task.completed_at is None
        assert task.status == "pending"
    finally:
        db.close()


def test_paused_plan_task_cannot_be_started_through_canonical_service():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        plan.status = "paused"
        plan.is_paused = True
        db.commit()

        with pytest.raises(TaskExecutionBlocked, match="not active"):
            start_task(db, task.id, patient.id)

        db.refresh(task)
        assert task.started_at is None
        assert task.status == "pending"
    finally:
        db.close()


def test_completion_requires_start_and_retry_does_not_rewrite_completion():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)

        with pytest.raises(TaskExecutionBlocked, match="Start the task"):
            complete_task(db, task.id, patient.id, completed_sets=2, completed_reps=8)

        started = start_task(db, task.id, patient.id, pain_level_before=2)
        assert started is not None
        assert started.status == "in_progress"
        completed = complete_task(
            db,
            task.id,
            patient.id,
            completed_sets=2,
            completed_reps=8,
            pain_level_after=3,
        )
        assert completed is not None
        assert completed.status == "completed"
        completed_at = completed.completed_at

        retried = complete_task(
            db,
            task.id,
            patient.id,
            completed_sets=99,
            completed_reps=99,
        )
        assert retried is not None
        assert retried.completed_at == completed_at
        assert retried.completed_sets == 2
        assert retried.completed_reps == 8
    finally:
        db.close()


def test_duration_task_records_actual_minutes_without_invented_repetitions():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = None
        task.prescribed_reps = None
        task.prescribed_duration_minutes = 20
        db.commit()

        start_task(db, task.id, patient.id)
        with pytest.raises(TaskExecutionBlocked, match="completed minutes"):
            complete_task(
                db,
                task.id,
                patient.id,
                completed_sets=None,
                completed_reps=None,
            )

        completed = complete_task(
            db,
            task.id,
            patient.id,
            completed_sets=None,
            completed_reps=None,
            completed_duration_minutes=18,
        )

        assert completed is not None
        assert completed.status == "completed"
        assert completed.completed_sets is None
        assert completed.completed_reps is None
        assert completed.completed_duration_minutes == 18
    finally:
        db.close()


def test_caregiver_cannot_complete_task_from_paused_plan(monkeypatch):
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = 2
        task.prescribed_reps = 8
        plan.status = "paused"
        plan.is_paused = True
        db.commit()

        monkeypatch.setattr(
            caregiver_endpoints,
            "verify_caregiver_patient_access",
            lambda **_: SimpleNamespace(id=77),
        )
        caregiver = SimpleNamespace(id=501, full_name="Caregiver", phone="+998900000501")

        with pytest.raises(HTTPException) as exc_info:
            caregiver_endpoints.log_task_for_patient(
                patient_id=patient.id,
                task_id=task.id,
                data=CaregiverTaskLogRequest(
                    assistance_level="moderate",
                    completed_sets=2,
                    completed_reps=8,
                ),
                current_user=caregiver,
                db=db,
            )

        assert getattr(exc_info.value, "status_code", None) == 409
        assert "not active" in str(getattr(exc_info.value, "detail", ""))

        db.refresh(task)
        assert task.status == "pending"
        assert task.completed_at is None
    finally:
        db.close()


def test_caregiver_duration_completion_uses_canonical_atomic_record(monkeypatch):
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = None
        task.prescribed_reps = None
        task.prescribed_duration_minutes = 20
        db.commit()

        monkeypatch.setattr(
            caregiver_endpoints,
            "verify_caregiver_patient_access",
            lambda **_: SimpleNamespace(id=77),
        )
        caregiver = SimpleNamespace(id=501, full_name="Caregiver", phone="+998900000501")

        result = caregiver_endpoints.log_task_for_patient(
            patient_id=patient.id,
            task_id=task.id,
            data=CaregiverTaskLogRequest(
                assistance_level="moderate",
                completed_duration_minutes=18,
                pain_level_before=2,
                pain_level_after=3,
                difficulty_rating=2,
                assistance_notes="Observed throughout",
            ),
            current_user=caregiver,
            db=db,
        )

        db.refresh(task)
        assert result["success"] is True
        assert task.status == "completed"
        assert task.started_at is not None
        assert task.completed_duration_minutes == 18
        assert task.completed_sets is None
        assert task.completed_reps is None
        assert task.logged_by_user_id == caregiver.id
        assert task.assisted_by_caregiver_link_id == 77
        assert task.assistance_level == "moderate"
        assert task.assistance_notes == "Observed throughout"
        assert task.caregiver_logged_at == task.completed_at
    finally:
        db.close()


def test_caregiver_duration_completion_fails_closed_without_actual_minutes(monkeypatch):
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = None
        task.prescribed_reps = None
        task.prescribed_duration_minutes = 20
        db.commit()

        monkeypatch.setattr(
            caregiver_endpoints,
            "verify_caregiver_patient_access",
            lambda **_: SimpleNamespace(id=77),
        )
        caregiver = SimpleNamespace(id=501, full_name="Caregiver", phone="+998900000501")

        with pytest.raises(HTTPException) as exc_info:
            caregiver_endpoints.log_task_for_patient(
                patient_id=patient.id,
                task_id=task.id,
                data=CaregiverTaskLogRequest(assistance_level="moderate"),
                current_user=caregiver,
                db=db,
            )

        assert exc_info.value.status_code == 409
        assert "completed minutes" in str(exc_info.value.detail)
        db.refresh(task)
        assert task.status == "pending"
        assert task.started_at is None
        assert task.completed_at is None
        assert task.logged_by_user_id is None
    finally:
        db.close()


def test_patient_exercise_compatibility_route_cannot_bypass_paused_plan():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = 2
        task.prescribed_reps = 8
        plan.status = "paused"
        plan.is_paused = True
        db.commit()

        with pytest.raises(HTTPException) as exc_info:
            patient_exercise_endpoints.complete_exercise(
                task_id=task.id,
                token_data=SimpleNamespace(id=patient.user_id),
                db=db,
                clinic_id=clinic.id,
            )

        assert exc_info.value.status_code == 409
        db.refresh(task)
        assert task.status == "pending"
        assert task.completed_at is None
        assert task.completed_sets is None
        assert task.completed_reps is None
    finally:
        db.close()


def test_patient_exercise_compatibility_route_requires_and_records_actual_duration():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = None
        task.prescribed_reps = None
        task.prescribed_duration_minutes = 20
        db.commit()
        start_task(db, task.id, patient.id)

        with pytest.raises(HTTPException) as exc_info:
            patient_exercise_endpoints.complete_exercise(
                task_id=task.id,
                request=None,
                token_data=SimpleNamespace(id=patient.user_id),
                db=db,
                clinic_id=clinic.id,
            )

        assert exc_info.value.status_code == 409
        assert "completed minutes" in str(exc_info.value.detail)

        result = patient_exercise_endpoints.complete_exercise(
            task_id=task.id,
            request=patient_exercise_endpoints.TaskCompleteRequest(completed_duration_minutes=18),
            token_data=SimpleNamespace(id=patient.user_id),
            db=db,
            clinic_id=clinic.id,
        )

        db.refresh(task)
        assert result["status"] == "completed"
        assert task.status == "completed"
        assert task.completed_duration_minutes == 18
        assert task.completed_sets is None
        assert task.completed_reps is None
    finally:
        db.close()


def test_offline_sync_cannot_mutate_another_patients_task(monkeypatch):
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        foreign_user = User(
            role="patient",
            is_active=True,
            phone="+998900000777",
            full_name="Foreign Patient",
        )
        db.add(foreign_user)
        db.flush()
        foreign_patient = Patient(
            clinic_id=clinic.id,
            user_id=foreign_user.id,
            enrollment_status="active",
        )
        db.add(foreign_patient)
        db.flush()
        foreign_plan = RehabPlan(
            clinic_id=clinic.id,
            patient_id=foreign_patient.id,
            status="active",
            diagnosis="foreign diagnosis",
            duration_weeks=4,
            output_language="en",
        )
        db.add(foreign_plan)
        db.flush()
        foreign_exercise = PlanExercise(
            plan_id=foreign_plan.id,
            exercise_id="ex-foreign",
            exercise_name="foreign exercise",
        )
        db.add(foreign_exercise)
        db.commit()
        foreign_task = _seed_task(
            db,
            foreign_patient,
            foreign_plan,
            foreign_exercise,
            clinic_id=clinic.id,
        )

        monkeypatch.setattr(sync_endpoints, "is_enabled", lambda *_, **__: True)
        result = sync_endpoints.sync_push(
            request=sync_endpoints.SyncPushRequest(
                device_id="patient-a-device",
                items=[
                    sync_endpoints.SyncPushItem(
                        table_name="daily_tasks",
                        record_id=foreign_task.id,
                        operation="UPDATE",
                        data={"status": "completed"},
                        client_timestamp="2026-08-18T00:00:00Z",
                    )
                ],
            ),
            db=db,
            current_user=SimpleNamespace(id=patient.user_id, role="patient"),
        )

        assert result["accepted"] == 0
        assert result["rejected"] == 1
        db.refresh(foreign_task)
        assert foreign_task.status == "pending"
    finally:
        db.close()


def test_offline_sync_records_owned_actual_duration_with_provenance(monkeypatch):
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = None
        task.prescribed_reps = None
        task.prescribed_duration_minutes = 20
        db.commit()

        monkeypatch.setattr(sync_endpoints, "is_enabled", lambda *_, **__: True)
        result = sync_endpoints.sync_push(
            request=sync_endpoints.SyncPushRequest(
                device_id="patient-device",
                items=[
                    sync_endpoints.SyncPushItem(
                        table_name="daily_tasks",
                        record_id=task.id,
                        operation="UPDATE",
                        data={
                            "status": "completed",
                            "completed_duration_minutes": 18,
                            "pain_level_after": 3,
                        },
                        client_timestamp=f"{task.scheduled_date.isoformat()}T12:00:00+05:00",
                    )
                ],
            ),
            db=db,
            current_user=SimpleNamespace(id=patient.user_id, role="patient"),
        )

        assert result["accepted"] == 1
        assert result["rejected"] == 0
        db.refresh(task)
        assert task.status == "completed"
        assert task.completed_duration_minutes == 18
        assert task.completed_sets is None
        assert task.completed_reps is None
        assert task.offline_completed is True
        assert task.offline_sync_id == f"patient-device:{task.id}"
        assert task.synced_at is not None
        assert task.completed_at.hour == 7
        ledger = db.query(SyncVersion).filter(SyncVersion.record_id == task.id).one()
        assert ledger.table_name == "daily_tasks"
        assert ledger.user_id == patient.user_id
    finally:
        db.close()


def test_session_completion_cannot_bypass_paused_plan():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = 2
        task.prescribed_reps = 8
        plan.status = "paused"
        plan.is_paused = True
        db.commit()

        with pytest.raises(HTTPException) as exc_info:
            session_endpoints.complete_session(
                request=session_endpoints.SessionCompleteRequest(task_ids=[task.id]),
                current_user=SimpleNamespace(id=patient.user_id),
                db=db,
            )

        assert exc_info.value.status_code == 409
        db.refresh(task)
        assert task.status == "pending"
        assert task.completed_at is None
        assert task.completed_sets is None
        assert task.completed_reps is None
    finally:
        db.close()


def test_session_completion_records_explicit_duration():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        task.prescribed_sets = None
        task.prescribed_reps = None
        task.prescribed_duration_minutes = 20
        db.commit()
        start_task(db, task.id, patient.id)

        result = session_endpoints.complete_session(
            request=session_endpoints.SessionCompleteRequest(
                tasks=[
                    session_endpoints.SessionTaskCompletion(
                        task_id=task.id,
                        completed_duration_minutes=18,
                        pain_level_after=3,
                    )
                ],
                session_duration_minutes=18,
            ),
            current_user=SimpleNamespace(id=patient.user_id),
            db=db,
        )

        db.refresh(task)
        assert result.status == "success"
        assert result.tasks_completed == 1
        assert task.status == "completed"
        assert task.completed_duration_minutes == 18
        assert task.completed_sets is None
        assert task.completed_reps is None
    finally:
        db.close()


def test_session_completion_rolls_back_batch_when_any_actual_dose_is_missing():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        first = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        second = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        first.prescribed_sets = 2
        first.prescribed_reps = 8
        second.prescribed_sets = 2
        second.prescribed_reps = 8
        db.commit()
        start_task(db, first.id, patient.id)
        start_task(db, second.id, patient.id)

        with pytest.raises(HTTPException) as exc_info:
            session_endpoints.complete_session(
                request=session_endpoints.SessionCompleteRequest(
                    tasks=[
                        session_endpoints.SessionTaskCompletion(
                            task_id=first.id,
                            completed_sets=2,
                            completed_reps=8,
                        ),
                        session_endpoints.SessionTaskCompletion(
                            task_id=second.id,
                            completed_sets=2,
                        ),
                    ]
                ),
                current_user=SimpleNamespace(id=patient.user_id),
                db=db,
            )

        assert exc_info.value.status_code == 409
        db.refresh(first)
        db.refresh(second)
        assert first.status == "in_progress"
        assert second.status == "in_progress"
        assert first.completed_at is None
        assert second.completed_at is None
    finally:
        db.close()


# ==============================================================================
# The mobile /start route — the 76a8da2a regression
#
# 76a8da2a put the `started_at` gate in the shared service and gave only the web
# path (`tasks.py`) its paired `POST /{id}/start`. `patient_exercises.py` is the
# router the mobile app actually calls, it is mounted whole on the mobile
# surface, and it had no way to satisfy the gate — so every completion answered
# 409 from 18 Aug 2026 until this route existed.
# ==============================================================================


def test_mobile_start_then_complete_records_the_completion():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)

        started = patient_exercise_endpoints.start_exercise(
            task_id=task.id,
            token_data=SimpleNamespace(id=patient.user_id),
            db=db,
            clinic_id=clinic.id,
        )
        assert started["status"] == "in_progress"
        assert started["started_at"] is not None

        completed = patient_exercise_endpoints.complete_exercise(
            task_id=task.id,
            token_data=SimpleNamespace(id=patient.user_id),
            db=db,
            clinic_id=clinic.id,
        )

        db.refresh(task)
        assert completed["status"] == "completed"
        assert task.completed_at is not None
    finally:
        db.close()


def test_mobile_complete_without_start_is_still_refused():
    """The gate stays a gate — /start is the way through it, not a removal of it."""
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)

        with pytest.raises(HTTPException) as exc_info:
            patient_exercise_endpoints.complete_exercise(
                task_id=task.id,
                token_data=SimpleNamespace(id=patient.user_id),
                db=db,
                clinic_id=clinic.id,
            )

        assert exc_info.value.status_code == 409
        assert "Start the task before recording completion." in str(exc_info.value.detail)
        db.refresh(task)
        assert task.completed_at is None
    finally:
        db.close()


def test_mobile_start_is_idempotent():
    """The mobile client fires this and forgets it, so a replay must not move the clock."""
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)

        first = patient_exercise_endpoints.start_exercise(
            task_id=task.id,
            token_data=SimpleNamespace(id=patient.user_id),
            db=db,
            clinic_id=clinic.id,
        )
        second = patient_exercise_endpoints.start_exercise(
            task_id=task.id,
            request=patient_exercise_endpoints.TaskStartRequest(pain_level_before=4),
            token_data=SimpleNamespace(id=patient.user_id),
            db=db,
            clinic_id=clinic.id,
        )

        assert second["started_at"] == first["started_at"]
        db.refresh(task)
        assert task.pain_level_before == 4
    finally:
        db.close()


def test_mobile_start_refuses_another_patients_task():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        other_user = User(role="patient", is_active=True, phone="+998900000999", full_name="Q")
        db.add(other_user)
        db.flush()
        other = Patient(clinic_id=clinic.id, user_id=other_user.id, enrollment_status="active")
        db.add(other)
        db.commit()

        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)

        with pytest.raises(HTTPException) as exc_info:
            patient_exercise_endpoints.start_exercise(
                task_id=task.id,
                token_data=SimpleNamespace(id=other.user_id),
                db=db,
                clinic_id=clinic.id,
            )

        assert exc_info.value.status_code == 404
        db.refresh(task)
        assert task.started_at is None
    finally:
        db.close()


def test_mobile_start_refuses_another_clinics_task():
    """404 like its sibling route, not the 409 `start_task`'s own guard would give."""
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        clinic_b = Clinic(name="B", slug="b", address="y", is_active=True)
        db.add(clinic_b)
        db.commit()

        foreign = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic_b.id)

        with pytest.raises(HTTPException) as exc_info:
            patient_exercise_endpoints.start_exercise(
                task_id=foreign.id,
                token_data=SimpleNamespace(id=patient.user_id),
                db=db,
                clinic_id=clinic.id,
            )

        assert exc_info.value.status_code == 404
        db.refresh(foreign)
        assert foreign.started_at is None
    finally:
        db.close()


def test_mobile_start_refuses_an_already_completed_task():
    db, clinic, patient, plan, plan_ex = _seed()
    try:
        task = _seed_task(db, patient, plan, plan_ex, clinic_id=clinic.id)
        start_task(db, task.id, patient.id)
        complete_task(
            db=db, task_id=task.id, patient_id=patient.id, completed_sets=None, completed_reps=None
        )

        with pytest.raises(HTTPException) as exc_info:
            patient_exercise_endpoints.start_exercise(
                task_id=task.id,
                token_data=SimpleNamespace(id=patient.user_id),
                db=db,
                clinic_id=clinic.id,
            )

        assert exc_info.value.status_code == 409
        assert "A completed task cannot be started again." in str(exc_info.value.detail)
    finally:
        db.close()
