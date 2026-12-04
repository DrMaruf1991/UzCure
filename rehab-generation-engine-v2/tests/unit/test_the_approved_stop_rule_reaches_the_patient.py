"""The doctor-approved safety detail must travel with the task.

`plan_slicer` builds the patient's `/api/dashboard/today` payload from the
`daily_tasks` row and reads `prescribed_hold_seconds`, `precautions` and
`stop_if_pain_exceeds` off it. The delivery INSERT wrote only
`exercise_name, prescribed_sets, prescribed_reps, prescribed_duration_minutes`,
so all three were NULL on every task it created.

Probed on a v2-delivered plan before the fix:

    hold_seconds=None  precautions=None  stop_if_pain_exceeds=None

An isometric hold therefore reached the patient with no hold time, and the
doctor-approved pain stop-rule -- the one instruction that tells a patient when
to STOP -- was simply absent from the surface the patient actually uses. The
doctor had reviewed and approved it; it just never travelled.

MEDIA IS DELIBERATELY NOT SNAPSHOTTED. `exercise_video_url` and
`exercise_thumbnail_url` exist on the task row, and copying a URL there would
freeze it for up to 28 days: stale when the doctor replaces the media, and
stripped of the storage SAS -- the exact failure corrected on the
patient-exercises path, where a raw registry URL copied onto a plan row bypassed
the token. Media is resolved at READ time from provenance.

HOW THIS IS PROVEN. Earlier revisions asserted on the SOURCE TEXT of the INSERT
statement (`'"hold_seconds": ex[7]' in block`). Such an assertion passes on a
statement that is never reached, on a bound parameter the VALUES clause drops,
and on a column whose value the database rejects -- and it pins the exact
literal spelling of an implementation detail, so a harmless rename breaks it
while a real regression can slip past. Every test below now EXECUTES
`_materialize_phase1_tasks_from_db` against a real database and reads the
resulting `daily_tasks` rows back.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.rehab_phase import RehabPhase
from tests.support import code_only
from tests.fixture_schema import create_tables

_PLAN = 90510
_PATIENT = 90511
_CLINIC = 90512

# The reviewed prescription. Every value is distinct so a task row cannot pass
# by carrying the right column with somebody else's number in it.
_HOLD_SECONDS = 45
_PRECAUTIONS = "No valsalva; stop if dizzy."
_STOP_IF_PAIN = 4
_SETS = 3
_REPS = 12
_DURATION_MINUTES = 7

# Media the doctor attached to the plan exercise. It must NOT be copied onto
# the task row -- see the module docstring.
_VIDEO_URL = "https://media.example/exercise.mp4?sig=SAS-TOKEN"
_THUMBNAIL_URL = "https://media.example/exercise.jpg?sig=SAS-TOKEN"

_TABLES = [
    DailyTask.__table__,
    PlanExercise.__table__,
    RehabPhase.__table__,
]


def _wipe(s) -> None:
    s.query(DailyTask).filter(DailyTask.plan_id == _PLAN).delete()
    s.query(PlanExercise).filter(PlanExercise.plan_id == _PLAN).delete()
    s.query(RehabPhase).filter(RehabPhase.plan_id == _PLAN).delete()
    s.commit()


@pytest.fixture
def db():
    from app.models.rehab_plan import RehabPlan
    from tests.support import ensure_plan_row

    create_tables(engine, [RehabPlan.__table__, *_TABLES])
    s = SessionLocal()
    _wipe(s)
    # plan_exercises.plan_id and daily_tasks.plan_id are real foreign keys, so
    # the plan these rows name has to exist -- along with its clinic and
    # patient. SQLite never checked; Postgres does.
    ensure_plan_row(s, plan_id=_PLAN, patient_id=_PATIENT, clinic_id=_CLINIC)
    s.commit()
    try:
        yield s
    finally:
        _wipe(s)
        s.close()


def _seed_approved_plan(db, **overrides) -> None:
    """The persisted plan tree as it stands the moment the doctor approves."""
    db.add(
        RehabPhase(
            plan_id=_PLAN,
            clinic_id=_CLINIC,
            phase_number=1,
            phase_name="Phase 1",
            expected_duration_days=2,
        )
    )
    fields = dict(
        sets=_SETS,
        reps=_REPS,
        hold_seconds=_HOLD_SECONDS,
        duration_minutes=_DURATION_MINUTES,
        precautions=_PRECAUTIONS,
        stop_if_pain_exceeds=_STOP_IF_PAIN,
    )
    fields.update(overrides)
    db.add(
        PlanExercise(
            plan_id=_PLAN,
            clinic_id=_CLINIC,
            phase_number=1,
            exercise_name="Isometric quad hold",
            exercise_id="ortho_knee_quad_iso_sit_001",
            # Every day, so the schedule filter cannot be what makes a row
            # appear or disappear in these assertions.
            days_per_week=7,
            frequency="daily",
            video_url=_VIDEO_URL,
            thumbnail_url=_THUMBNAIL_URL,
            **fields,
        )
    )
    db.commit()


def _deliver(db) -> int:
    """Run the REAL delivery writer and return how many tasks it materialised."""
    written = SqlPlanWriter(db)._materialize_phase1_tasks_from_db(
        plan_id=_PLAN,
        patient_id=_PATIENT,
        clinic_id=_CLINIC,
        anchor=date(2026, 9, 7),  # a Monday; irrelevant at days_per_week=7
        now=datetime.now(timezone.utc),
    )
    db.commit()
    db.expire_all()
    return written


def _tasks(db) -> list[DailyTask]:
    return (
        db.query(DailyTask)
        .filter(DailyTask.plan_id == _PLAN)
        .order_by(DailyTask.scheduled_date)
        .all()
    )


# ── The regression ─────────────────────────────────────────────────────────


def test_the_stop_rule_reaches_the_task_the_patient_executes(db):
    """THE REGRESSION, executed. The doctor-approved stop rule must be ON the row."""
    _seed_approved_plan(db)
    assert _deliver(db) == 2, "phase 1 lasts two days at seven days a week"

    for task in _tasks(db):
        assert task.stop_if_pain_exceeds == _STOP_IF_PAIN, (
            "the one instruction that tells a patient when to STOP never "
            "reached the surface the patient uses"
        )
        assert task.precautions == _PRECAUTIONS
        assert task.prescribed_hold_seconds == _HOLD_SECONDS, (
            "an isometric hold reached the patient with no hold time"
        )


def test_the_reviewed_dose_travels_unchanged(db):
    """Sets, reps and duration are the prescription; none may be re-invented."""
    _seed_approved_plan(db)
    _deliver(db)

    task = _tasks(db)[0]
    assert task.prescribed_sets == _SETS
    assert task.prescribed_reps == _REPS
    assert task.prescribed_duration_minutes == _DURATION_MINUTES
    assert task.exercise_name == "Isometric quad hold"
    assert task.plan_exercise_id is not None, "the task must name its provenance"


def test_an_absent_safety_value_is_carried_as_absent_not_invented(db):
    """A plan that prescribes no stop rule must not acquire one in delivery.

    The complement of the regression: the fix must copy the reviewed value,
    including the reviewed decision NOT to set one. A default injected here
    would be an un-reviewed clinical instruction.
    """
    _seed_approved_plan(
        db, hold_seconds=None, precautions=None, stop_if_pain_exceeds=None
    )
    _deliver(db)

    task = _tasks(db)[0]
    assert task.prescribed_hold_seconds is None
    assert task.precautions is None
    assert task.stop_if_pain_exceeds is None


def test_media_is_not_frozen_into_the_task_row(db):
    """A snapshotted URL goes stale and loses its SAS.

    The plan exercise carries both media URLs, so a writer that snapshotted
    them would put them on the row. They must arrive NULL and be resolved at
    read time from provenance instead.
    """
    _seed_approved_plan(db)
    _deliver(db)

    for task in _tasks(db):
        assert task.exercise_video_url is None, (
            "a media URL frozen onto the task row goes stale for up to 28 days "
            "and loses its storage SAS"
        )
        assert task.exercise_thumbnail_url is None


# ── The structural invariant, now executed ─────────────────────────────────


def test_the_reader_and_the_writer_agree_on_every_clinical_field(db):
    """Every clinical field `plan_slicer` reads off the task must ARRIVE on it.

    The reader's field set is derived from `plan_slicer`'s own source, so a
    field added there in future is picked up automatically. What changed is the
    verdict: instead of grepping the INSERT for the field's NAME, this seeds the
    matching `plan_exercises` column with a distinct value, runs the writer, and
    requires the value to be present on the persisted row. A field named in the
    statement but bound to nothing, or dropped by the database, now fails.
    """
    from app.services import plan_slicer

    # `code_only` strips comments and docstrings first. plan_slicer's prose
    # necessarily NAMES these fields, and deriving from raw source would pick a
    # field out of an explanation and demand the writer carry a column that no
    # reader ever touches.
    read_fields = set(
        re.findall(
            r"task\.(prescribed_\w+|precautions|stop_if_pain_exceeds)",
            code_only(plan_slicer),
        )
    )
    assert read_fields, "the reader-field derivation matched nothing; it has drifted"

    # `prescribed_x` on the task is `x` on the plan exercise. Derived, not
    # listed, so the mapping cannot silently go stale.
    source_columns = {c.name for c in PlanExercise.__table__.columns}
    values: dict[str, object] = {}
    probe = 91
    for field in sorted(read_fields):
        source = field[len("prescribed_") :] if field.startswith("prescribed_") else field
        assert source in source_columns, (
            f"plan_slicer reads task.{field} and plan_exercises has no {source!r} "
            "column to carry it -- the delivery writer has nothing to copy"
        )
        column = PlanExercise.__table__.columns[source]
        if str(column.type).upper().startswith("INT"):
            probe += 1
            values[source] = probe
        else:
            values[source] = f"probe-{source}"

    _seed_approved_plan(db, **values)
    _deliver(db)

    task = _tasks(db)[0]
    missing = {
        field: values[field[len("prescribed_") :] if field.startswith("prescribed_") else field]
        for field in sorted(read_fields)
        if getattr(task, field) is None
    }
    assert not missing, (
        "plan_slicer reads these off the delivered task and the delivery "
        f"writer never put them there: {missing}"
    )
    for field in sorted(read_fields):
        source = field[len("prescribed_") :] if field.startswith("prescribed_") else field
        assert getattr(task, field) == values[source], (
            f"task.{field} does not carry the approved plan_exercises.{source} value"
        )
