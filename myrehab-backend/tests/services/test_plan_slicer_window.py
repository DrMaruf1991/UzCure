"""PlanSlicer.get_patient_window — the patient's 3-day full-detail rolling window.

Locks in the C1 contract: the patient sees today + the next N-1 days, every day in
FULL detail (sets/reps/video), bounded by the doctor-configured preview window, and
nothing beyond it. This is the patient dashboard's primary plan view.
"""

from datetime import timedelta
from app.core.clinic_time import clinic_today

from types import SimpleNamespace

import pytest

from app.db.database import Base, engine, SessionLocal
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.patient import Patient

from tests.support import ensure_plan_exercise, ensure_referenced_rows
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.plan_visibility import PlanVisibilityRule
from app.services.plan_slicer import PlanSlicer
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.schemas.dashboard import DashboardWindowResponse

# Postgres-only, and marked so the SQLite gate excludes it.
#
# This file asserts on a full clinical graph: patient -> plan -> plan_exercise ->
# daily_task. `plan_exercises` is one of 25 tables (of 185) that
# create_all_sqlite_safe omits, because its PostgreSQL-only column types have no
# SQLite variant. On SQLite the table simply does not exist, which is why every
# DailyTask here used to carry a hardcoded plan_exercise_id=1 pointing at nothing.
#
# Asserting referential behaviour against a schema missing the referenced table
# proves nothing, so this runs where the schema is complete.
pytestmark = pytest.mark.integration


@pytest.fixture()
def db():
    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def _seed(db, *, preview_days=3, confirmed=True):
    """A patient with an active plan, a preview window, and tasks for today..+4."""
    today = clinic_today()
    ensure_referenced_rows(db, clinic_id=1, user_id=9001)
    pat = Patient(user_id=9001, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Test diagnosis")
    db.add(plan)
    db.flush()
    db.add(
        PlanVisibilityRule(
            plan_id=plan.id,
            patient_id=pat.id,
            preview_days=preview_days,
            show_rest_days=True,
            rest_day_message="Rest today",
        )
    )
    layout = [
        (0, ["Quad sets", "Heel slides"]),
        (1, ["Squats"]),
        (2, ["Lunges"]),
        (3, ["BeyondWindow"]),  # must NOT appear in a 3-day window
        (4, ["WayBeyond"]),
    ]
    # Match a genuinely approved plan-specific attachment, not a source label.
    raw = {"phases": [{"phase_number": 1, "exercises": []}], "__meta": {"confirmed_media": {}}}
    for offset, names in layout:
        for n in names:
            index = len(raw["phases"][0]["exercises"])
            source = {"name": n, "video_url": "http://v/" + n}
            raw["phases"][0]["exercises"].append(source)
            if confirmed:
                raw["__meta"]["confirmed_media"][f"phases.0.exercises.{index}"] = {
                    "asset_id": f"fixture-preview-{index}", "url": source["video_url"],
                    "exercise_fingerprint": exercise_fingerprint(source),
                }
            prescribed = PlanExercise(plan_id=plan.id, clinic_id=1, exercise_name=n,
                phase_number=1, sort_order=100 + index, exercise_id="fixture_movement_001", video_url="http://v/" + n, video_source="doctor_added")
            db.add(prescribed)
            db.flush()
            db.add(
                DailyTask(
                    patient_id=pat.id,
                    plan_id=plan.id,
                    plan_exercise_id=prescribed.id,
                    clinic_id=1,
                    scheduled_date=today + timedelta(days=offset),
                    exercise_name=n,
                    prescribed_sets=3,
                    prescribed_reps=10,
                    exercise_video_url="http://v/" + n,
                    status="pending",
                )
            )
    plan.is_approved = True
    plan.ai_raw_response = raw
    db.commit()
    return pat, plan


def test_window_returns_exactly_three_days(db):
    pat, _ = _seed(db, preview_days=3)
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["has_plan"] is True
    assert res["window_days"] == 3
    assert len(res["days"]) == 3
    assert res["days"][0]["is_today"] is True
    assert res["days"][0]["day_offset"] == 0
    assert res["days"][2]["day_offset"] == 2


def test_window_excludes_days_beyond_the_window(db):
    pat, _ = _seed(db, preview_days=3)
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    names = [t["name"] for day in res["days"] for t in day["tasks"]]
    assert "BeyondWindow" not in names
    assert "WayBeyond" not in names
    # The in-window exercises are all present.
    assert "Quad sets" in names
    assert "Heel slides" in names
    assert "Squats" in names
    assert "Lunges" in names


def test_every_visible_day_has_full_detail(db):
    # The whole point of C1: unlike the limited preview, future days carry full
    # detail (sets/reps/video), not just name + duration.
    pat, _ = _seed(db, preview_days=3)
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    for day in res["days"]:
        for task in day["tasks"]:
            assert "sets" in task and task["sets"] == 3
            assert "reps" in task and task["reps"] == 10
            assert "video_url" in task and task["video_url"].startswith("http://v/")


def test_visible_window_does_not_deliver_unconfirmed_source_labels(db):
    pat, _ = _seed(db, confirmed=False)
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    tasks = [task for day in res["days"] for task in day["tasks"]]
    assert tasks
    assert all(task["sets"] == 3 and task["reps"] == 10 for task in tasks)
    assert all(task["video_url"] is None for task in tasks)


def test_window_binds_every_task_to_the_exact_selected_plan(db):
    pat, plan = _seed(db, preview_days=3)
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["plan_id"] == plan.id
    assert res["plan_status"] == "active"
    for day in res["days"]:
        for task in day["tasks"]:
            assert task["plan_id"] == plan.id


def test_paused_window_exposes_identity_and_status_without_tasks(db):
    pat, plan = _seed(db, preview_days=3)
    plan.status = "paused"
    db.commit()
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["has_plan"] is True
    assert res["plan_id"] == plan.id
    assert res["plan_status"] == "paused"
    assert res["is_paused"] is True
    assert res["days"] == []


def test_window_response_schema_preserves_plan_identity_and_task_binding(db):
    pat, plan = _seed(db, preview_days=3)
    payload = PlanSlicer(db).get_patient_window(pat.id, days=3)
    serialized = DashboardWindowResponse.model_validate(payload).model_dump()
    assert serialized["plan_id"] == plan.id
    assert serialized["plan_status"] == "active"
    assert serialized["days"][0]["tasks"][0]["plan_id"] == plan.id


def test_delivered_window_preserves_exact_non_active_status(db):
    pat, plan = _seed(db, preview_days=3)
    db.query(RehabPlan).filter(RehabPlan.patient_id == pat.id, RehabPlan.id != plan.id).update(
        {RehabPlan.is_current_version: False}, synchronize_session=False
    )
    plan.is_current_version = True
    plan.status = "delivered"
    db.commit()
    serialized = DashboardWindowResponse.model_validate(
        PlanSlicer(db).get_patient_window(pat.id, days=3)
    ).model_dump()
    assert serialized["has_plan"] is True
    assert serialized["plan_id"] == plan.id
    assert serialized["plan_status"] == "delivered"
    assert all(task["plan_id"] == plan.id for day in serialized["days"] for task in day["tasks"])


def test_no_plan_response_model_remains_backward_compatible(db):
    ensure_referenced_rows(db, clinic_id=1, user_id=9099)
    pat = Patient(user_id=9099, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.commit()
    serialized = DashboardWindowResponse.model_validate(
        PlanSlicer(db).get_patient_window(pat.id, days=3)
    ).model_dump()
    assert serialized["has_plan"] is False
    assert serialized["plan_id"] is None
    assert serialized["plan_status"] is None
    assert serialized["days"] == []


def test_window_capped_by_doctor_preview_days(db):
    # Even if the caller asks for more days than the doctor allows, the window is
    # clamped to preview_days.
    pat, _ = _seed(db, preview_days=2)
    res = PlanSlicer(db).get_patient_window(pat.id, days=7)
    assert res["window_days"] == 2
    assert res["max_window_days"] == 2
    assert len(res["days"]) == 2


def test_window_hard_capped_at_three_days_regardless_of_preview_or_request(db):
    # Product rule: the patient sees only a short near-term horizon so a long
    # (e.g. 8-month) plan never overwhelms them; the whole plan stays server-side.
    # Even with the production default preview_days=7 AND a large client request,
    # the window must be hard-capped to PATIENT_MAX_VISIBLE_DAYS (3).
    pat, _ = _seed(db, preview_days=7)
    res = PlanSlicer(db).get_patient_window(pat.id, days=10)
    assert res["window_days"] == 3
    assert len(res["days"]) == 3
    names = [t["name"] for day in res["days"] for t in day["tasks"]]
    assert "BeyondWindow" not in names  # day 3 must not leak
    assert "WayBeyond" not in names


def test_preview_stays_within_the_three_day_horizon(db):
    # The lighter preview view EXCLUDES today (starts at tomorrow), so to keep the
    # SAME 3-calendar-day horizon as the window (today + next 2), it shows at most
    # 2 days (tomorrow + the day after) — never a long forecast of the whole plan.
    pat, _ = _seed(db, preview_days=7)
    res = PlanSlicer(db).get_patient_preview(pat.id, days=10)
    assert len(res["days"]) == 2
    # Nothing at or beyond calendar day 3 leaks.
    names = [t["name"] for day in res["days"] for t in day.get("tasks", [])]
    assert "BeyondWindow" not in names and "WayBeyond" not in names


def _complete_day(db, pat, plan, *, offset):
    """Mark every task on today+offset as completed (patient finished that day)."""
    today = clinic_today()
    target = today + timedelta(days=offset)
    tasks = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == pat.id,
            DailyTask.plan_id == plan.id,
            DailyTask.scheduled_date == target,
        )
        .all()
    )
    for t in tasks:
        t.status = "completed"
    db.commit()


def test_window_rolls_forward_when_today_is_fully_completed(db):
    # Completion-driven horizon (product request): once the patient finishes EVERY
    # task for the current day, that day drops off the front and the next day rolls
    # into view "in logical sequence" — finishing day 1 reveals day 4. The window
    # anchors on the patient's earliest UNFINISHED day, not the raw calendar day.
    pat, plan = _seed(db, preview_days=7)

    # Baseline: nothing completed → window opens on today (day 0), day 3 hidden.
    base = PlanSlicer(db).get_patient_window(pat.id, days=3)
    base_names = [t["name"] for day in base["days"] for t in day["tasks"]]
    assert "Quad sets" in base_names and "BeyondWindow" not in base_names
    assert base["days"][0]["is_today"] is True

    # Patient finishes today (day 0). The window must roll to [day1, day2, day3].
    _complete_day(db, pat, plan, offset=0)
    rolled = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert len(rolled["days"]) == 3
    # The completed day is gone; day 3 (previously beyond the window) is now visible.
    names = [t["name"] for day in rolled["days"] for t in day["tasks"]]
    assert "Quad sets" not in names and "Heel slides" not in names
    assert "Squats" in names  # day 1
    assert "Lunges" in names  # day 2
    assert "BeyondWindow" in names  # day 3 — rolled into view
    assert "WayBeyond" not in names  # day 4 still beyond the 3-day horizon
    # First visible day is now day 1 (offset 1); no day claims to be calendar-today.
    assert rolled["days"][0]["day_offset"] == 1
    assert all(d["is_today"] is False for d in rolled["days"])


def test_window_rolls_past_multiple_completed_days(db):
    # Finishing several leading days in a row keeps rolling the anchor forward.
    pat, plan = _seed(db, preview_days=7)
    _complete_day(db, pat, plan, offset=0)
    _complete_day(db, pat, plan, offset=1)
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][0]["day_offset"] == 2
    names = [t["name"] for day in res["days"] for t in day["tasks"]]
    assert "Lunges" in names and "BeyondWindow" in names and "WayBeyond" in names
    assert "Quad sets" not in names and "Squats" not in names


def test_window_does_not_roll_on_partial_completion(db):
    # A day is only "done" when EVERY task is completed. One of two tasks left
    # undone keeps the window anchored on today so the patient still sees the rest.
    pat, plan = _seed(db, preview_days=7)
    today = clinic_today()
    one = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == pat.id, DailyTask.scheduled_date == today)
        .first()
    )
    one.status = "completed"
    db.commit()
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][0]["is_today"] is True
    assert res["days"][0]["day_offset"] == 0
    names = [t["name"] for day in res["days"] for t in day["tasks"]]
    assert "Heel slides" in names  # the still-pending task remains visible


def test_window_does_not_roll_past_a_rest_day(db):
    # A rest day (no tasks) is a legitimate day to show, not an auto-completed one;
    # the roll-forward must stop at it rather than skipping over recovery.
    today = clinic_today()
    ensure_referenced_rows(db, clinic_id=1, user_id=9004)
    pat = Patient(user_id=9004, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Test diagnosis")
    db.add(plan)
    db.flush()
    db.add(
        PlanVisibilityRule(
            plan_id=plan.id,
            patient_id=pat.id,
            preview_days=7,
            show_rest_days=True,
            rest_day_message="Rest today",
        )
    )
    # Today has a task (completed); tomorrow is a rest day; day 2 has a task.
    db.add(
        DailyTask(
            patient_id=pat.id, plan_id=plan.id, plan_exercise_id=ensure_plan_exercise(db, plan_id=plan.id, clinic_id=1), clinic_id=1,
            scheduled_date=today, exercise_name="Done", prescribed_sets=3,
            prescribed_reps=10, status="completed",
        )
    )
    db.add(
        DailyTask(
            patient_id=pat.id, plan_id=plan.id, plan_exercise_id=ensure_plan_exercise(db, plan_id=plan.id, clinic_id=1), clinic_id=1,
            scheduled_date=today + timedelta(days=2), exercise_name="Later",
            prescribed_sets=3, prescribed_reps=10, status="pending",
        )
    )
    db.commit()
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    # Rolls past the completed today, then STOPS at tomorrow's rest day.
    assert res["days"][0]["day_offset"] == 1
    assert res["days"][0]["day_type"] == "rest"


def _add_task(db, pat, plan, *, offset, name, status="pending"):
    """Add a single task on today+offset (offset<0 = a past day) with a status."""
    today = clinic_today()
    db.add(
        DailyTask(
            patient_id=pat.id,
            plan_id=plan.id,
            plan_exercise_id=ensure_plan_exercise(db, plan_id=plan.id, clinic_id=1),
            clinic_id=1,
            scheduled_date=today + timedelta(days=offset),
            exercise_name=name,
            prescribed_sets=3,
            prescribed_reps=10,
            exercise_video_url="http://v/" + name,
            status=status,
        )
    )
    db.commit()


def test_window_recalls_a_missed_past_day(db):
    # Missed days are NOT silently skipped: an unfinished past day is recalled to
    # the FRONT of the window so the patient resumes in sequence and catches up.
    pat, plan = _seed(db, preview_days=7)  # today..+4 pending
    _add_task(db, pat, plan, offset=-2, name="MissedLeg", status="missed")
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    first = res["days"][0]
    assert first["day_offset"] == -2  # window opens on the missed day
    assert first["is_current"] is True
    assert first["is_overdue"] is True
    assert first["is_today"] is False  # it is NOT calendar-today
    names = [t["name"] for day in res["days"] for t in day["tasks"]]
    assert "MissedLeg" in names


def test_window_recalls_a_pending_past_day_before_the_sweeper_runs(db):
    # A past day may still be 'pending' (the missed-task sweeper runs at 17:30);
    # it must recall the same way a 'missed' one does.
    pat, plan = _seed(db, preview_days=7)
    _add_task(db, pat, plan, offset=-1, name="Yesterday", status="pending")
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][0]["day_offset"] == -1


def test_window_recalls_the_oldest_missed_day_first(db):
    pat, plan = _seed(db, preview_days=7)
    _add_task(db, pat, plan, offset=-1, name="RecentMiss", status="missed")
    _add_task(db, pat, plan, offset=-4, name="OldMiss", status="missed")
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][0]["day_offset"] == -4  # resume from the oldest gap


def test_completing_a_recalled_day_advances_to_the_next_gap(db):
    pat, plan = _seed(db, preview_days=7)
    _add_task(db, pat, plan, offset=-3, name="Miss3", status="missed")
    _add_task(db, pat, plan, offset=-1, name="Miss1", status="missed")
    assert PlanSlicer(db).get_patient_window(pat.id, days=3)["days"][0]["day_offset"] == -3
    _complete_day(db, pat, plan, offset=-3)  # patient catches up on the oldest gap
    assert PlanSlicer(db).get_patient_window(pat.id, days=3)["days"][0]["day_offset"] == -1


def test_window_recall_is_bounded_by_lookback(db):
    # A lapse older than the recall horizon is the doctor's call (they are alerted
    # and can re-anchor) — it must NOT resurface as an ancient backlog.
    pat, plan = _seed(db, preview_days=7)
    _add_task(db, pat, plan, offset=-30, name="AncientMiss", status="missed")
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][0]["day_offset"] == 0  # opens on today, not the ancient gap
    names = [t["name"] for day in res["days"] for t in day["tasks"]]
    assert "AncientMiss" not in names


def test_window_does_not_recall_completed_past_days(db):
    pat, plan = _seed(db, preview_days=7)
    _add_task(db, pat, plan, offset=-2, name="DoneEarlier", status="completed")
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][0]["day_offset"] == 0  # nothing outstanding behind us


def test_window_prefetches_tasks_in_one_query_on_the_hot_path(db):
    # This view is polled. An adherent patient (no missed days → the recall scan
    # walks the whole lookback) must NOT cost one query per looked-back day; the
    # range is prefetched once. Guards against an N+1 regression on a hot path.
    from sqlalchemy import event

    pat, plan = _seed(db, preview_days=7)
    # Fill the whole recall lookback with COMPLETED days so the backward scan has to
    # walk all of them without finding a gap — the worst case for query count.
    for off in range(1, 15):
        _add_task(db, pat, plan, offset=-off, name=f"Done{off}", status="completed")

    daily_task_selects = []

    def _count(conn, cursor, statement, params, context, executemany):
        if "daily_task" in statement.lower() and statement.lstrip().lower().startswith("select"):
            daily_task_selects.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _count)
    try:
        PlanSlicer(db).get_patient_window(pat.id, days=3)
    finally:
        event.remove(engine, "before_cursor_execute", _count)

    # One prefetch over the range covers the 14-day backward scan AND the 3-day
    # render. (A couple of unrelated lookups — plan/visibility — are separate and do
    # not hit daily_task, so this bound stays tight.)
    assert len(daily_task_selects) <= 2, (
        f"expected the hot path to prefetch tasks, got {len(daily_task_selects)} "
        f"daily_task SELECTs"
    )


def test_window_no_active_plan_is_safe(db):
    ensure_referenced_rows(db, clinic_id=1, user_id=9002)
    pat = Patient(user_id=9002, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.commit()
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["has_plan"] is False
    assert res["days"] == []


def test_rest_day_message_when_no_tasks(db):
    today = clinic_today()
    ensure_referenced_rows(db, clinic_id=1, user_id=9003)
    pat = Patient(user_id=9003, clinic_id=1, enrollment_status="active")
    db.add(pat)
    db.flush()
    plan = RehabPlan(patient_id=pat.id, clinic_id=1, status="active", diagnosis="Test diagnosis")
    db.add(plan)
    db.flush()
    db.add(
        PlanVisibilityRule(
            plan_id=plan.id,
            patient_id=pat.id,
            preview_days=3,
            show_rest_days=True,
            rest_day_message="Take it easy today",
        )
    )
    # Only today has a task; tomorrow + day after are rest days.
    db.add(
        DailyTask(
            patient_id=pat.id,
            plan_id=plan.id,
            plan_exercise_id=ensure_plan_exercise(db, plan_id=plan.id, clinic_id=1),
            clinic_id=1,
            scheduled_date=today,
            exercise_name="Quad sets",
            prescribed_sets=3,
            prescribed_reps=10,
            status="pending",
        )
    )
    db.commit()
    res = PlanSlicer(db).get_patient_window(pat.id, days=3)
    assert res["days"][1]["day_type"] == "rest"
    assert res["days"][1]["rest_message"] == "Take it easy today"


def _with_null_preview_days(db, slicer):
    """Make the slicer see a visibility rule whose preview_days is None.

    Injected rather than written to the DB. Two reasons it cannot simply be
    seeded:

    * Passing ``preview_days=None`` through the ORM does NOT store NULL --
      SQLAlchemy substitutes the Python-side ``default=7`` at flush -- so an
      ORM-seeded test is VACUOUS and passes with or without the guard.
    * Raw SQL used to work, but v1035 made the column NOT NULL, so a NULL can no
      longer exist in a freshly built schema at all.

    The read-time guard still matters: rows that were NULL before v1035 ran, and
    any environment where it has not yet been applied. Injecting keeps that
    contract under test without depending on a state the schema now forbids.
    """
    real = slicer._get_active_plan_and_rules

    def fake(patient_id):
        plan, vis = real(patient_id)
        stand_in = SimpleNamespace(
            preview_days=None,  # the legacy NULL
            show_rest_days=getattr(vis, "show_rest_days", True),
            rest_day_message=getattr(vis, "rest_day_message", None),
        )
        return plan, stand_in

    slicer._get_active_plan_and_rules = fake
    return slicer


def test_window_survives_null_preview_days(db):
    """A NULL preview_days must not 500 the patient's dashboard.

    The guard was ``if visibility else 7``, which covers a MISSING row but not a
    NULL column, so None reached min(days, None, MAX) and raised "'<' not supported
    between instances of 'NoneType' and 'int'". Observed in production 2026-07-18:
    /api/dashboard/window returned 500 on every request for an affected patient,
    while /today, /progress, /streak and /phases (which never compute max_days)
    stayed healthy.
    """
    pat, _ = _seed(db, preview_days=3)
    slicer = _with_null_preview_days(db, PlanSlicer(db))

    res = slicer.get_patient_window(pat.id, days=3)
    assert res["has_plan"] is True
    # Falls back to 7, then clamps to the hard horizon: a 3-day request is honored.
    assert res["window_days"] == 3
    assert len(res["days"]) == 3


def test_preview_survives_null_preview_days(db):
    """Same NULL guard on the sibling endpoint, which shared the defect."""
    pat, _ = _seed(db, preview_days=3)
    slicer = _with_null_preview_days(db, PlanSlicer(db))

    res = slicer.get_patient_preview(pat.id, days=3)
    assert res["has_plan"] is True
    # preview EXCLUDES today, so its horizon is PATIENT_MAX_VISIBLE_DAYS - 1 = 2.
    assert res["preview_days"] == 2
    assert len(res["days"]) == 2
