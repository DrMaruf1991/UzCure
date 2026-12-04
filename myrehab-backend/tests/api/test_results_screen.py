"""The Natija screen: GET /api/patient/results.

Real SQLite, real queries. The two facts this file exists to freeze are that a
REST DAY does not break the streak -- the card's own caption promises exactly
that, and the endpoint it replaced broke on one -- and that the screen is a
bounded number of queries rather than one per day.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_results_screen.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.api.endpoints import patient_results as screen
from app.api.endpoints.patient_my_disease import recovery_start_date
from app.core.clinic_time import CLINIC_TZ, clinic_today
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.rehab_progress import RehabProgress
from app.models.sync_version import SyncVersion
from app.models.user import User
from app.services.adherence import current_streak, day_records
from app.services.task_scheduler import TaskSchedulerService

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    RehabPlan.__table__,
    # `recovery_start_date` reads it; the screen never writes it.
    RehabProgress.__table__,
    PlanExercise.__table__,
    DailyTask.__table__,
    DailyLog.__table__,
    SyncVersion.__table__,
]

def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


class World:
    """One clinic, one patient, one plan — plus whatever a test adds to it."""

    def __init__(self, db, clinic, user, patient, plan, exercise):
        # The clock is read when the test builds its world, once: the clinic day the screen counts from
        # and one instant for every stamp. A module-level clinic_today() is read at collection, and a
        # midnight between collection and the run put the scheduled days one day behind the screen's.
        self.today = clinic_today()
        self.now = datetime.now(timezone.utc)
        self.db = db
        self.clinic = clinic
        self.user = user
        self.patient = patient
        self.plan = plan
        self.exercise = exercise

    def day(self, offset: int, *, tasks: int = 2, done: int = 0, status: str = "completed",
            plan=None, clinic=None, dead: int = 0) -> date:
        """Schedule `tasks` on today-offset, `done` of them in `status`.

        `dead` marks tasks the patient dismissed: `task_service.skip_task`
        stamps `completed_at` on a SKIPPED exercise, which is why the streak
        cannot be read off that column.
        """
        when = self.today - timedelta(days=offset)
        plan = plan or self.plan
        clinic = clinic or self.clinic
        for index in range(tasks):
            if index < done:
                state, stamp = status, self.now
            elif index < done + dead:
                state, stamp = "skipped", self.now
            else:
                state, stamp = "pending", None
            self.db.add(
                DailyTask(
                    patient_id=self.patient.id,
                    plan_id=plan.id,
                    plan_exercise_id=self.exercise.id,
                    clinic_id=clinic.id,
                    scheduled_date=when,
                    exercise_name="Walk",
                    status=state,
                    completed_at=stamp,
                )
            )
        self.db.commit()
        return when

    def pain(self, offset: int, score: int, note: str = "ached all evening") -> None:
        self.db.add(
            DailyLog(
                patient_id=self.patient.id,
                log_date=self.today - timedelta(days=offset),
                pain_score=score,
                pain_location="knee",
                pain_notes=note,
                notes=note,
            )
        )
        self.db.commit()


def _world(**patient_kwargs) -> World:
    db = TestingSessionLocal()
    clinic = Clinic(name="A", slug="a", address="x", is_active=True)
    db.add(clinic)
    db.flush()
    user = User(role="patient", is_active=True, phone="+998900000123", full_name="P")
    db.add(user)
    db.flush()
    patient = Patient(user_id=user.id, clinic_id=clinic.id, **patient_kwargs)
    db.add(patient)
    db.flush()
    plan = RehabPlan(
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="active",
        diagnosis="test diagnosis",
        duration_weeks=13,
        output_language="en",
    )
    db.add(plan)
    db.flush()
    exercise = PlanExercise(plan_id=plan.id, exercise_id="ex-1", exercise_name="test exercise")
    db.add(exercise)
    db.commit()
    return World(db, clinic, user, patient, plan, exercise)


def _screen(world: World, db=None):
    return screen.get_results(
        current_user=SimpleNamespace(id=world.user.id),
        db=db or world.db,
        clinic_id=world.clinic.id,
    )


# ---------------------------------------------------------------------------
# The streak, which is what the whole exercise was about
# ---------------------------------------------------------------------------


def test_a_rest_day_does_not_break_the_streak():
    """The caption under the number reads "Rest days do not reduce your
    progress". The endpoint this replaced returned 5 for this patient."""
    world = _world()
    for offset in range(30):
        if offset == 5:
            continue  # the plan scheduled nothing: a rest day
        world.day(offset, tasks=2, done=2)

    assert _screen(world).streak.days == 29


def test_a_skipped_exercise_is_not_a_completed_day():
    """`skip_task` stamps `completed_at`, so the old `completed_at IS NOT NULL`
    test paid out a streak for work the patient explicitly declined."""
    world = _world()
    world.day(0, tasks=2, done=2)
    world.day(1, tasks=2, done=1, dead=1)  # one done, one skipped
    world.day(2, tasks=2, done=2)

    assert _screen(world).streak.days == 1


def test_a_flagged_exercise_still_counts_as_performed():
    """The patient did the exercise; the flag is what doing it triggered."""
    world = _world()
    world.day(0, tasks=1, done=1, status="flagged")
    world.day(1, tasks=1, done=1)

    assert _screen(world).streak.days == 2


def test_today_being_unfinished_does_not_reset_the_streak():
    """At nine in the morning the patient has not failed, they have not started."""
    world = _world()
    world.day(0, tasks=3, done=0)
    for offset in range(1, 6):
        world.day(offset, tasks=2, done=2)

    assert _screen(world).streak.days == 5


def test_a_past_day_left_unfinished_ends_the_streak():
    world = _world()
    for offset in range(6):
        world.day(offset, tasks=2, done=2 if offset != 3 else 1)

    assert _screen(world).streak.days == 3


def test_another_clinics_work_is_not_in_this_clinics_streak():
    """`/api/dashboard/streak` filtered on patient_id alone and counted both.

    The other clinic's day is left UNFINISHED, so if it leaked into this
    clinic's records it would cut the streak in half rather than extend it.
    """
    world = _world()
    other = Clinic(name="B", slug="b", address="y", is_active=True)
    world.db.add(other)
    world.db.commit()
    for offset in range(4):
        world.day(offset, tasks=1, done=1)
    world.day(2, tasks=3, done=0, clinic=other)

    assert _screen(world).streak.days == 4


def test_the_dashboard_streak_and_the_results_streak_now_agree():
    """The regression this whole change exists to prevent: 5 versus 88."""
    world = _world()
    for offset in range(30):
        if offset == 5:
            continue
        world.day(offset, tasks=2, done=2)

    from_screen = _screen(world).streak.days
    from_dashboard = TaskSchedulerService(world.db).get_patient_streak(
        world.patient.id, world.clinic.id
    )["current_streak"]
    assert from_screen == from_dashboard == 29


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


def test_the_screen_is_a_handful_of_queries_not_one_per_day():
    """Measured at 380 SELECTs for a 365-day patient before this endpoint."""
    world = _world()
    for offset in range(365):
        world.day(offset, tasks=3, done=3)
        world.pain(offset, score=4)

    statements: list[str] = []
    listener = lambda conn, cur, stmt, params, ctx, many: statements.append(stmt)
    event.listen(engine, "before_cursor_execute", listener)
    try:
        result = _screen(world, db=TestingSessionLocal())
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert result.streak.days == 365
    assert len(selects) <= 8, f"{len(selects)} queries: {selects}"
    # And the day table is read by ONE aggregate rather than walked per day.
    assert len([s for s in selects if "GROUP BY" in s.upper()]) == 1


def test_reading_the_screen_writes_nothing():
    """Unlike `GET /api/patient/progress`, which inserts a RehabProgress row."""
    world = _world()
    world.day(0, tasks=1, done=1)

    writes: list[str] = []

    def _watch(conn, cur, stmt, params, ctx, many):
        if stmt.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            writes.append(stmt)

    event.listen(engine, "before_cursor_execute", _watch)
    try:
        _screen(world, db=TestingSessionLocal())
    finally:
        event.remove(engine, "before_cursor_execute", _watch)

    assert writes == []


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def test_the_sessions_card_shows_both_numbers_the_screen_prints():
    """"46 / 52" — `/api/patient/progress` divided them and returned only 88%."""
    world = _world()
    for offset in range(10):
        world.day(offset, tasks=2, done=2 if offset % 3 else 1)

    # offsets 0, 3, 6 and 9 were left half done.
    sessions = _screen(world).sessions
    assert (sessions.completed, sessions.scheduled) == (6, 10)


def test_a_day_the_plan_has_not_reached_yet_is_not_a_missed_session():
    """Task generation runs nightly; a pre-generated future row is not a miss."""
    world = _world()
    world.day(0, tasks=1, done=1)
    world.day(-3, tasks=1, done=0)  # three days from now

    sessions = _screen(world).sessions
    assert (sessions.completed, sessions.scheduled) == (1, 1)


# ---------------------------------------------------------------------------
# Pain
# ---------------------------------------------------------------------------


def test_the_chart_returns_weekly_means_not_the_patients_diary():
    world = _world()
    for offset in range(28):
        world.pain(offset, score=1 + offset // 7, note="private text")

    pain = _screen(world).pain
    assert len(pain.weeks) <= 5
    assert all(week.days_logged > 0 for week in pain.weeks)
    # Nothing on this screen can carry free text the patient wrote.
    assert "private text" not in _screen(world).model_dump_json()


def test_a_week_the_patient_never_logged_is_omitted_not_plotted_as_zero():
    """A zero on a pain chart reads as "no pain", not as "did not report"."""
    world = _world()
    world.pain(0, score=3)
    world.pain(21, score=7)

    weeks = _screen(world).pain.weeks
    assert len(weeks) == 2
    assert [w.score for w in weeks] == [7.0, 3.0]


def test_the_direction_needs_a_whole_point_before_it_claims_anything():
    """Same deadband `/api/outcomes` applies to clinician pain assessments."""
    world = _world()
    world.pain(21, score=5)
    world.pain(0, score=4)  # exactly one point: not enough

    assert _screen(world).pain.direction == "same"


@pytest.mark.parametrize(
    "then, now, expected",
    [(7, 3, "down"), (3, 7, "up"), (5, 5, "same")],
)
def test_the_direction_is_arithmetic_on_the_patients_own_numbers(then, now, expected):
    world = _world()
    world.pain(21, score=then)
    world.pain(0, score=now)

    assert _screen(world).pain.direction == expected


def test_no_direction_is_claimed_from_a_single_week():
    world = _world()
    world.pain(0, score=8)

    pain = _screen(world).pain
    assert pain.direction is None
    assert pain.baseline == pain.latest == 8.0


def test_a_patient_who_never_logged_pain_gets_an_empty_chart_not_an_error():
    world = _world()
    world.day(0, tasks=1, done=1)

    pain = _screen(world).pain
    assert pain.weeks == [] and pain.direction is None and pain.baseline is None


# ---------------------------------------------------------------------------
# Header, week strip, review row
# ---------------------------------------------------------------------------


def test_the_header_date_is_the_one_the_disease_screen_counts_days_from():
    """"Since 14 July · 34 days" here and "Day 34" there are one fact."""
    world = _world()
    shared = recovery_start_date(world.db, world.patient, world.plan)
    since = _screen(world).since

    assert since.start_date == shared
    assert since.days == max(1, (world.today - shared).days + 1)


def test_this_week_marks_today_and_leaves_tomorrow_in_the_future():
    world = _world()
    world.day(0, tasks=2, done=2)

    week = _screen(world).this_week
    assert len(week) == 7
    assert [day.weekday for day in week] == list(range(7))
    today_bar = next(day for day in week if day.is_today)
    assert today_bar.date == world.today and today_bar.state == "complete"
    assert all(day.state == "future" for day in week if day.date > world.today)


def test_a_rest_day_this_week_reads_as_rest_and_a_skipped_one_as_missed(monkeypatch):
    # A fixed Wednesday for the world AND the screen (both read clinic_today()): Monday and Tuesday
    # have elapsed whatever weekday the gate runs. It read the real clock and skipped on Mondays,
    # so release gate 550f427 (Monday 2026-10-12) counted 69 skips against 68 and stopped.
    wednesday = date(2026, 10, 7)
    monkeypatch.setitem(globals(), "clinic_today", lambda: wednesday)
    monkeypatch.setattr(screen, "clinic_today", lambda: wednesday)
    world = _world()
    monday = world.today - timedelta(days=world.today.weekday())
    assert world.today == wednesday and monday == date(2026, 10, 5)
    world.day((world.today - monday).days, tasks=2, done=0)

    week = {day.date: day.state for day in _screen(world).this_week}
    assert week[monday] == "missed"
    # Tuesday had nothing scheduled at all.
    assert week[monday + timedelta(days=1)] == "rest"


def test_partial_work_is_neither_complete_nor_missed():
    world = _world()
    world.day(0, tasks=3, done=1)

    today_bar = next(day for day in _screen(world).this_week if day.is_today)
    assert today_bar.state == "partial"
    assert (today_bar.done, today_bar.scheduled) == (1, 3)


def test_the_review_row_is_absent_when_no_doctor_reviewed_anything():
    """The calm recovery in the design gets no "Dr X has seen this" line."""
    world = _world()
    world.day(0, tasks=1, done=1)

    assert _screen(world).clinician_review is None


def test_the_review_row_names_the_doctor_and_says_what_was_reviewed():
    world = _world()
    doctor = User(role="doctor", is_active=True, phone="+998900000999", full_name="Dr M. S.")
    world.db.add(doctor)
    world.db.commit()
    world.day(1, tasks=1, done=1, status="flagged")
    task = world.db.query(DailyTask).first()
    task.clinician_reviewed_at = world.now
    task.clinician_reviewed_by = doctor.id
    task.clinician_review_disposition = "continue"
    world.db.commit()

    review = _screen(world).clinician_review
    assert review is not None
    assert review.doctor_name == "Dr M. S."
    # Named for what the database actually recorded, so the client cannot
    # render it as "your doctor read your pain chart".
    assert review.scope == "safety_flag"


def test_a_review_stamped_late_at_night_utc_is_dated_by_the_clinic_day():
    """Tashkent is UTC+5: 20:00 UTC is already tomorrow morning there."""
    world = _world()
    world.day(1, tasks=1, done=1, status="flagged")
    task = world.db.query(DailyTask).first()
    stamped = datetime(2026, 3, 4, 20, 30, tzinfo=timezone.utc)
    task.clinician_reviewed_at = stamped
    task.clinician_reviewed_by = None
    task.clinician_review_disposition = "continue"
    world.db.commit()

    review = _screen(world).clinician_review
    assert review.reviewed_on == stamped.astimezone(CLINIC_TZ).date() == date(2026, 3, 5)


def test_the_whole_screen_serialises():
    world = _world()
    for offset in range(9):
        world.day(offset, tasks=2, done=2)
        world.pain(offset, score=6 - offset // 3)

    payload = _screen(world).model_dump(mode="json")
    assert set(payload) == {
        "since",
        "pain",
        "streak",
        "sessions",
        "this_week",
        "clinician_review",
    }
    assert payload["streak"]["days"] == 9
    assert payload["pain"]["scale_max"] == 10


def test_a_brand_new_patient_gets_a_drawable_screen_with_nothing_in_it():
    world = _world()

    result = _screen(world)
    assert result.streak.days == 0
    assert (result.sessions.completed, result.sessions.scheduled) == (0, 0)
    assert len(result.this_week) == 7
    assert result.since.start_date is not None  # enrolled_at is NOT NULL


def test_the_horizon_is_a_ceiling_even_for_a_plan_that_started_years_ago():
    """`day_records` must clamp a caller-supplied `since`, not trust it."""
    world = _world()
    world.day(0, tasks=1, done=1)

    records = day_records(
        world.db,
        world.patient.id,
        world.clinic.id,
        until=world.today,
        since=world.today - timedelta(days=4000),
    )
    assert current_streak(records, today=world.today) == 1
