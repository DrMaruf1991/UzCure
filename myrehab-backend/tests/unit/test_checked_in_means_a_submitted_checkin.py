""""Checked in today" means the patient submitted today's check-in, not that a
day row exists: an exercise-pain review, an SOS or a vitals reading creates
that row too, and the app then hid the check-in and showed "safety check
passed" right after a pain-7 exercise."""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.clinic_time import clinic_today
from app.models.daily_log import DailyLogReview
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.services.task_service import complete_task
from tests.unit.test_checkin_notice_outcome_is_durable import _schema, world  # noqa: F401


def checked_in(world):
    response = world.client.get("/api/checkin/today")
    assert response.status_code == 200, response.text
    return response.json()["has_checked_in"]


def exercise_pain(world, pain):
    world.plan(None)
    plan = world.db.query(RehabPlan).filter(RehabPlan.patient_id == world.patient.id).one()
    # Any exercise of the plan: the full suite can leave the fixture plan more than one.
    exercise = world.db.query(PlanExercise).filter(PlanExercise.plan_id == plan.id).order_by(PlanExercise.id).first()
    task = DailyTask(patient_id=world.patient.id, clinic_id=world.clinic.id, plan_id=plan.id,
                     plan_exercise_id=exercise.id, scheduled_date=clinic_today(),
                     exercise_name="Fixture", stop_if_pain_exceeds=None,
                     status="in_progress", started_at=datetime.now(timezone.utc))
    world.db.add(task)
    world.db.commit()
    complete_task(world.db, task.id, world.patient.id, None, None, pain_level_after=pain)


def test_exercise_pain_review_is_not_a_checkin(world):
    world.assign()
    exercise_pain(world, 7)

    world.db.expire_all()
    assert world.db.query(DailyLogReview).filter(
        DailyLogReview.patient_id == world.patient.id,
        DailyLogReview.review_code == "PLAN_STOP_THRESHOLD_UNAVAILABLE").count() == 1
    assert checked_in(world) is False

    world.checkin(pain_score=3)
    assert checked_in(world) is True


def test_sos_alone_is_not_a_checkin(world):
    world.assign()
    response = world.client.post("/api/checkin/something-wrong", json={"description": "Knee is hot."})
    assert response.status_code == 200, response.text

    assert checked_in(world) is False


def test_the_reminder_job_asks_the_same_question(world):
    from app.services.exercise_reminder_job import _checked_in_today

    world.assign()
    exercise_pain(world, 7)
    assert _checked_in_today(world.db, world.patient.id, clinic_today()) is False

    world.checkin(pain_score=3)
    assert _checked_in_today(world.db, world.patient.id, clinic_today()) is True
