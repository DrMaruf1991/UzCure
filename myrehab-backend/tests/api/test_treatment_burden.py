"""The treatment-burden engine counts the day honestly, and changes nothing.

v7 section 27 requires the total daily load to reach the clinician who reviews a
plan. Measured on production before this existed: a patient eight weeks after an
ischaemic stroke carried 12 exercises, 2 medication doses, 2 measurements and a
daily check-in, and no clinician surface reported any of it.

Two properties matter and both are asserted here:

  it counts what the patient is actually asked to do — per DOSE, not per drug,
  because three-times-daily is three interruptions to their day; and

  it changes nothing. An engine that could quietly drop a prescribed task would
  be a worse defect than the one it was built to fix (v7 section 27A: automation
  must not independently change prescribed treatment).
"""

from __future__ import annotations

import os
from datetime import timedelta
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_treatment_burden.db")
os.environ.setdefault("ENVIRONMENT", "test")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.core.clinic_time import clinic_today
from app.models.clinic import Clinic
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_medication import PatientMedication
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.sync_version import SyncVersion
from app.models.user import User
from app.services.treatment_burden import compute_patient_burden

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    RehabPlan.__table__,
    PlanExercise.__table__,
    DailyTask.__table__,
    PatientMedication.__table__,
    SyncVersion.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _seed(*, exercises=0, dose_times_per_med=(), monitoring=0, with_plan=True, suffix="a"):
    """``suffix`` keeps clinic slug and phone unique when one test seeds twice."""
    db = TestingSessionLocal()
    clinic = Clinic(name=f"Clinic {suffix}", slug=suffix, address="x", is_active=True)
    db.add(clinic)
    db.flush()
    user = User(
        role="patient",
        is_active=True,
        phone=f"+99890000{abs(hash(suffix)) % 10000:04d}",
        full_name="P",
    )
    db.add(user)
    db.flush()
    patient = Patient(clinic_id=clinic.id, user_id=user.id, enrollment_status="active")
    db.add(patient)
    db.flush()

    plan = None
    if with_plan:
        raw = {
            "monitoring_parameters": [
                {"parameter": f"p{i}", "label": f"Parameter {i}"} for i in range(monitoring)
            ]
        }
        plan = RehabPlan(
            clinic_id=clinic.id,
            patient_id=patient.id,
            status="active",
            is_approved=True,
            is_current_version=True,
            diagnosis="ischaemic stroke, right hemiparesis",
            duration_weeks=4,
            output_language="en",
            ai_raw_response=raw,
        )
        db.add(plan)
        db.flush()
        plan_exercise = PlanExercise(
            plan_id=plan.id, exercise_id="ex-1", exercise_name="Tekis yerda yurish"
        )
        db.add(plan_exercise)
        db.flush()
        for i in range(exercises):
            db.add(
                DailyTask(
                    patient_id=patient.id,
                    plan_id=plan.id,
                    plan_exercise_id=plan_exercise.id,
                    clinic_id=clinic.id,
                    scheduled_date=clinic_today(),
                    status="pending",
                    exercise_name=f"exercise {i}",
                )
            )

    for i, times in enumerate(dose_times_per_med):
        db.add(
            PatientMedication(
                patient_id=patient.id,
                drug_name=f"Drug {i}",
                is_active=True,
                dose_times=list(times),
            )
        )
    db.commit()
    return db, patient, plan


def _component(burden, key):
    return next(c.count for c in burden.components if c.key == key)


def test_counts_the_real_day():
    """The production case: 12 exercises, 2 single-dose drugs. (Home measurements
    left the plan on 2026-10-01, so a plan prescribes none to count.)"""
    db, patient, _ = _seed(exercises=12, dose_times_per_med=(["08:00"], ["20:00"]), monitoring=2)
    try:
        burden = compute_patient_burden(db, patient.id)
        assert _component(burden, "exercises") == 12
        assert _component(burden, "medication_doses") == 2
        assert _component(burden, "symptom_checkin") == 1
        assert burden.total == 15, (
            f"total was {burden.total}; the clinician must see the whole day, not a part of it"
        )
    finally:
        db.close()


def test_a_dose_is_a_demand_not_a_drug():
    """Three-times-daily is three interruptions, and must count as three.

    Counting per drug would report 1 where the patient experiences 3, which
    understates exactly what this engine exists to expose.
    """
    db, patient, _ = _seed(dose_times_per_med=(["08:00", "14:00", "20:00"],))
    try:
        burden = compute_patient_burden(db, patient.id)
        assert _component(burden, "medication_doses") == 3
    finally:
        db.close()


def test_a_plan_prescribes_no_measurements_to_count():
    """Retired 2026-10-01: even a plan stored with home-monitoring parameters
    adds no "measurements" demand; the component is gone."""
    db, patient, _ = _seed(monitoring=3)
    try:
        keys = {c.key for c in compute_patient_burden(db, patient.id).components}
        assert "measurements" not in keys
    finally:
        db.close()

def test_no_active_plan_means_no_checkin_demand():
    db, patient, _ = _seed(with_plan=False)
    try:
        burden = compute_patient_burden(db, patient.id)
        assert _component(burden, "symptom_checkin") == 0
        assert burden.total == 0
    finally:
        db.close()


def test_computing_burden_changes_nothing():
    """The engine reports. It must never remove, reorder or alter prescribed care."""
    db, patient, plan = _seed(exercises=5, dose_times_per_med=(["08:00", "20:00"],), monitoring=2)
    try:
        before_tasks = db.query(DailyTask).filter(DailyTask.patient_id == patient.id).count()
        before_meds = (
            db.query(PatientMedication).filter(PatientMedication.patient_id == patient.id).count()
        )
        before_status = plan.status

        compute_patient_burden(db, patient.id)
        compute_patient_burden(db, patient.id)  # twice: idempotent, still inert

        assert (
            db.query(DailyTask).filter(DailyTask.patient_id == patient.id).count() == before_tasks
        ), "computing burden deleted or added a prescribed task"
        assert (
            db.query(PatientMedication).filter(PatientMedication.patient_id == patient.id).count()
            == before_meds
        ), "computing burden altered the medication list"
        db.refresh(plan)
        assert plan.status == before_status, "computing burden changed the plan"
    finally:
        db.close()


def test_reports_no_verdict():
    """v7 forbids inventing a clinically meaningful threshold.

    A high number must not come back labelled "excessive" — the tolerable load
    differs per patient, and that judgement belongs to a clinician.
    """
    db, patient, _ = _seed(exercises=40, dose_times_per_med=(["08:00"] * 6,), monitoring=5)
    try:
        payload = compute_patient_burden(db, patient.id).to_dict()
        assert payload["total_daily_demands"] > 40
        blob = str(payload).lower()
        for word in ("excessive", "too high", "exceeds", "warning", "unsafe"):
            assert word not in blob, (
                f"payload asserted a verdict ({word!r}); the engine reports composition, "
                f"not a clinical judgement"
            )
        assert "clinical judgement" in payload["assessment"]
    finally:
        db.close()


def test_only_todays_tasks_count():
    """Tomorrow's scheduled work is not today's burden."""
    db, patient, plan = _seed(exercises=3)
    try:
        exercise = db.query(PlanExercise).filter(PlanExercise.plan_id == plan.id).first()
        db.add(
            DailyTask(
                patient_id=patient.id,
                plan_id=plan.id,
                plan_exercise_id=exercise.id,
                clinic_id=plan.clinic_id,
                scheduled_date=clinic_today() + timedelta(days=1),
                status="pending",
                exercise_name="tomorrow",
            )
        )
        db.commit()
        assert _component(compute_patient_burden(db, patient.id), "exercises") == 3
    finally:
        db.close()
