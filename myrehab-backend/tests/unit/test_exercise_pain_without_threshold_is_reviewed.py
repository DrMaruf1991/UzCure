"""Pain reported after an exercise whose plan states no stop threshold goes to
clinician review, as a check-in's does (PLAN_STOP_THRESHOLD_UNAVAILABLE)."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.core.clinic_time import clinic_today
from app.db.database import Base, SessionLocal, engine
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog, DailyLogReview
from app.models.daily_task import DailyTask
from app.models.doctor_patient import DoctorPatient
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.services.task_service import complete_task
from tests.conftest_sqlite_helper import create_all_sqlite_safe

CODE = "PLAN_STOP_THRESHOLD_UNAVAILABLE"


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


class World:
    def __init__(self, db, doctor, patient, clinic, plan):
        self.db, self.doctor, self.patient, self.clinic, self.plan = db, doctor, patient, clinic, plan

    def task(self, threshold):
        exercise = PlanExercise(plan_id=self.plan.id, exercise_name="Fixture", is_active=True,
                                exercise_id=f"FX-{uuid4().hex[:6]}", stop_if_pain_exceeds=threshold)
        self.db.add(exercise)
        self.db.commit()
        task = DailyTask(patient_id=self.patient.id, clinic_id=self.clinic.id, plan_id=self.plan.id,
                         plan_exercise_id=exercise.id, scheduled_date=clinic_today(),
                         exercise_name="Fixture", stop_if_pain_exceeds=threshold,
                         status="in_progress", started_at=datetime.now(timezone.utc))
        self.db.add(task)
        self.db.commit()
        return task

    def done(self, task, pain):
        return complete_task(self.db, task.id, self.patient.id, None, None, pain_level_after=pain)

    def notices(self):
        self.db.expire_all()
        return self.db.query(Notification).filter(
            Notification.user_id == self.doctor.id, Notification.patient_id == self.patient.id,
            Notification.notification_type == "checkin_review").all()

    def reviews(self):
        self.db.expire_all()
        return self.db.query(DailyLogReview).filter(
            DailyLogReview.patient_id == self.patient.id, DailyLogReview.review_code == CODE).all()


@pytest.fixture
def world():
    db = SessionLocal()
    tag = uuid4().hex[:8]
    clinic = Clinic(name="Task Clinic", slug=f"task-{tag}", city="Tashkent", is_active=True)
    db.add(clinic)
    db.commit()
    doctor, patient_user = User(role="doctor", is_active=True), User(role="patient", is_active=True)
    db.add_all([doctor, patient_user])
    db.commit()
    patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active",
                      primary_language="ru")
    db.add(patient)
    db.commit()
    db.add(DoctorPatient(doctor_id=doctor.id, patient_id=patient.id, clinic_id=clinic.id, status="active"))
    plan = RehabPlan(clinic_id=clinic.id, patient_id=patient.id, doctor_id=doctor.id, status="delivered",
                     is_approved=True, is_current_version=True, diagnosis="Synthetic fixture",
                     plan_text="Synthetic fixture", version_number=1.0, output_language="ru",
                     ai_raw_response={})
    db.add(plan)
    db.commit()
    try:
        yield World(db, doctor, patient, clinic, plan)
    finally:
        db.rollback()
        db.close()


def test_pain_after_exercise_without_threshold_notifies_doctor(world):
    world.done(world.task(None), 7)

    notices = world.notices()
    assert len(notices) == 1
    assert notices[0].template_params["pain_score"] == 7
    assert [r.trigger_pain_score for r in world.reviews()] == [7]


def test_same_pain_twice_notifies_once(world):
    world.done(world.task(None), 7)
    world.done(world.task(None), 7)

    assert len(world.notices()) == 1


def test_pain_zero_raises_nothing(world):
    world.done(world.task(None), 0)

    assert world.notices() == []
    assert world.reviews() == []


def test_task_with_threshold_keeps_red_flag_rule(world):
    task = world.done(world.task(5), 7)

    assert task.red_flag_triggered is True
    assert world.reviews() == []


def test_a_failed_review_write_keeps_the_completion(world, monkeypatch):
    import app.services.checkin_review as review

    def boom(*a, **k):
        raise RuntimeError("synthetic review failure")

    monkeypatch.setattr(review, "raise_review", boom)
    task = world.done(world.task(None), 7)

    world.db.expire_all()
    assert world.db.get(DailyTask, task.id).status == "completed"
