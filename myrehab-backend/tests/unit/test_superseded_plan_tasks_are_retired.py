"""A patient must never be given the union of two plan versions.

`create_new_version` demotes the old plan and copies its exercises, but never
touched `daily_tasks`. `get_or_generate_today_tasks` queries by
`patient_id + scheduled_date` with NO plan filter. So from the moment a new
version was activated, the patient's list was the UNION of v1.0 and v1.1 —
including any exercise v1.1 REMOVED.

That is the dangerous direction. A version is most often cut precisely because
something became contraindicated, so the exercise most likely to survive as a
duplicate is the one the doctor just decided the patient must not do.

The B-16 note on the activation path names this exact scenario — an empty
dashboard after re-versioning — and fixed only half of it: it ADDS tasks for the
new version and never retires the old ones.

The correct seam is ACTIVATION, not versioning: `create_new_version` produces
`status="draft", is_approved=False`, so deleting the old tasks there would strip
a live patient's plan while the doctor is still editing the draft.

HOW THIS IS PROVEN. Earlier revisions of this file read `task_scheduler.py` and
`plan_approval.py` as TEXT and asserted on substrings — `"def
retire_superseded_pending_tasks(" in source`, `retire_index < generate_index`.
Every one of those passes on a codebase where the method exists and is never
called, where the call sits after a `return`, or where the query is written
correctly and filters on the wrong column. The two endpoint tests below now CALL
the endpoints and observe what happens to the patient's rows; the scheduler
tests run the real query against real tasks. The final test states the invariant
in the READER's own terms — the un-filtered `patient_id + scheduled_date` query
the patient's dashboard actually issues.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.api.endpoints import plan_approval
from app.core.clinic_time import clinic_today
from app.db.database import SessionLocal, engine
from app.models.ai_audit_log import AIAuditLog
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.daily_task import DailyTask
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.services.task_scheduler import TaskSchedulerService
from tests.fixture_schema import create_tables

_PATIENT = 90610
_CLINIC = 90611
_DOCTOR = 90612

_TABLES = [
    RehabPlan.__table__,
    DailyTask.__table__,
    PlanExercise.__table__,
    AIAuditLog.__table__,
    # verify_plan_access consults the assignment table even for the owner.
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,  # DoctorPatient selectin-loads its history
]


class _OwningDoctor:
    """The doctor who treats this patient now (an active DoctorPatient assignment,
    seeded in `db`) and owns every plan here, so `verify_plan_access` passes and
    the endpoint under test is the activation logic itself rather than the
    authorisation ladder (which has its own tests). Authorship alone no longer
    admits a doctor (doctor_holds_plan, 7f2c2a7d). Until 2026-09-29 this stand-in was an admin, which
    short-circuited that ladder; system administration is not clinical access
    any more (app/api/deps/patient_access.py), so the owner stands here instead."""

    id = _DOCTOR
    role = "doctor"


def _wipe(s) -> None:
    s.query(DailyTask).filter(DailyTask.patient_id == _PATIENT).delete()
    s.query(PlanExercise).filter(PlanExercise.clinic_id == _CLINIC).delete()
    s.query(RehabPlan).filter(RehabPlan.patient_id == _PATIENT).delete()
    s.query(AIAuditLog).filter(AIAuditLog.patient_id == _PATIENT).delete()
    s.commit()


@pytest.fixture
def db():
    from tests.support import ensure_patient_row

    create_tables(engine, _TABLES)
    s = SessionLocal()
    _wipe(s)
    # The clinic, the doctor and the patient these ids name must exist before a
    # plan can reference them. SQLite does not check that; Postgres, which is
    # what production runs, rejects every insert here without it.
    ensure_patient_row(s, patient_id=_PATIENT, clinic_id=_CLINIC, doctor_id=_DOCTOR)
    if not s.query(DoctorPatient).filter_by(doctor_id=_DOCTOR, patient_id=_PATIENT, clinic_id=_CLINIC).first():
        s.add(DoctorPatient(doctor_id=_DOCTOR, patient_id=_PATIENT, clinic_id=_CLINIC, status="active"))
    s.commit()
    try:
        yield s
    finally:
        _wipe(s)
        s.close()


def _plan(db, plan_id: int, **kw) -> RehabPlan:
    fields = dict(
        id=plan_id,
        patient_id=_PATIENT,
        clinic_id=_CLINIC,
        doctor_id=_DOCTOR,
        status="active",
        diagnosis="test",
        is_approved=True,
        is_current_version=True,
        version_number=1.0,
    )
    fields.update(kw)
    p = RehabPlan(**fields)
    db.add(p)
    db.commit()
    return p


def _task_extra(references: dict) -> dict:
    """Fill any other NOT NULL column the model declares, so the fixture is not
    coupled to the table's full shape.

    A NOT NULL column that is a FOREIGN KEY cannot take the placeholder 1 --
    SQLite accepted it, Postgres rejects it. Those come from `references`,
    holding ids this fixture really created.
    """
    extra = {}
    for col in DailyTask.__table__.columns:
        if col.name in {"id", "patient_id", "plan_id", "scheduled_date", "status", "clinic_id"}:
            continue
        if col.nullable or col.default is not None or col.server_default is not None:
            continue
        if col.foreign_keys:
            assert col.name in references, (
                f"daily_tasks.{col.name} is a NOT NULL foreign key this fixture does not "
                "create; add it to `references` rather than letting it default to 1"
            )
            extra[col.name] = references[col.name]
            continue
        extra[col.name] = 1 if str(col.type).upper().startswith("INT") else "x"
    return extra


def _task(db, plan_id: int, *, days: int, status: str = "pending", name: str = "ex") -> DailyTask:
    from tests.support import ensure_plan_exercise

    references = {
        "plan_exercise_id": ensure_plan_exercise(db, plan_id=plan_id, clinic_id=_CLINIC),
    }
    t = DailyTask(
        patient_id=_PATIENT,
        clinic_id=_CLINIC,
        plan_id=plan_id,
        scheduled_date=clinic_today() + timedelta(days=days),
        status=status,
        exercise_name=name,
        **{k: v for k, v in _task_extra(references).items() if k != "exercise_name"},
    )
    db.add(t)
    db.commit()
    return t


def _ids(rows) -> set[int]:
    return {r.id for r in rows}


def _tasks_of(db, plan_id: int) -> list[DailyTask]:
    db.expire_all()
    return db.query(DailyTask).filter(DailyTask.plan_id == plan_id).all()


# ── The core defect, executed against real rows ────────────────────────────


def test_the_superseded_version_loses_its_future_prescription(db):
    """THE REGRESSION. v1's future pending tasks must not outlive activation."""
    _plan(db, 1001, is_current_version=False)                    # v1, superseded
    _plan(db, 1002, parent_plan_id=1001, version_number=1.1)     # v1.1, incoming
    for d in (1, 2, 3):
        _task(db, 1001, days=d, name="contraindicated")
    _task(db, 1002, days=1, name="revised")

    removed = TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PATIENT, keep_plan_id=1002
    )

    assert removed == 3
    assert _tasks_of(db, 1001) == [], (
        "the exercise the doctor just removed is still scheduled for the patient"
    )
    assert len(_tasks_of(db, 1002)) == 1, "the incoming version's own tasks must survive"


def test_history_is_never_deleted(db):
    """Completed work is adherence evidence; a re-version does not undo it.

    `flagged` is included deliberately: a task the patient flagged is a
    clinical signal awaiting review, and deleting it would erase the report.
    """
    _plan(db, 2001, is_current_version=False)
    _plan(db, 2002, parent_plan_id=2001, version_number=1.1)

    kept = {
        status: _task(db, 2001, days=1, status=status).id
        for status in ("completed", "skipped", "flagged")
    }
    doomed = _task(db, 2001, days=1, status="pending").id

    TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PATIENT, keep_plan_id=2002
    )

    surviving = _ids(_tasks_of(db, 2001))
    assert set(kept.values()) <= surviving, (
        f"history was deleted: {sorted(set(kept.values()) - surviving)}"
    )
    assert doomed not in surviving


def test_a_past_pending_day_is_a_record_not_a_prescription(db):
    """Yesterday's missed session is a fact; only the FUTURE is re-prescribed."""
    _plan(db, 3001, is_current_version=False)
    _plan(db, 3002, parent_plan_id=3001, version_number=1.1)
    past = _task(db, 3001, days=-2).id
    _task(db, 3001, days=+2)

    TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PATIENT, keep_plan_id=3002
    )

    assert _ids(_tasks_of(db, 3001)) == {past}


def test_the_patient_is_never_shown_the_union_of_two_versions(db):
    """THE INVARIANT, STATED THE WAY THE PATIENT'S SCREEN STATES IT.

    `get_or_generate_today_tasks` selects on `patient_id + scheduled_date` with
    NO plan filter, so the only thing standing between the patient and both
    prescriptions at once is that the superseded rows are gone. This asserts on
    exactly that query rather than on a per-plan count.
    """
    _plan(db, 4001, is_current_version=False)
    _plan(db, 4002, parent_plan_id=4001, version_number=1.1)
    _task(db, 4001, days=1, name="contraindicated-after-review")
    _task(db, 4002, days=1, name="revised")

    TaskSchedulerService(db).retire_superseded_pending_tasks(
        patient_id=_PATIENT, keep_plan_id=4002
    )

    db.expire_all()
    tomorrow = clinic_today() + timedelta(days=1)
    shown = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == _PATIENT,
            DailyTask.scheduled_date == tomorrow,
        )
        .all()
    )
    assert [t.exercise_name for t in shown] == ["revised"], (
        "the patient's day is the union of both plan versions, including the "
        "exercise the new version removed"
    )


# ── The activation seam ────────────────────────────────────────────────────


def _activatable(db, plan_id: int, **kw) -> RehabPlan:
    """A plan in the exact state `activate_plan` requires."""
    return _plan(
        db,
        plan_id,
        status="delivered",
        is_approved=True,
        planned_start_date=datetime.now(timezone.utc) - timedelta(days=1),
        readiness_check_completed=True,
        readiness_check_passed=True,
        **kw,
    )


def test_activation_retires_the_superseded_tasks_and_does_it_first(db, monkeypatch):
    """Run the REAL activation endpoint and watch what it does, in what order.

    Order matters: generating first would leave a window in which the patient's
    un-filtered day query returns both prescriptions. `generate_on_approval` is
    stubbed (its own generation behaviour has its own tests) so this asserts on
    the activation path's sequencing and on the rows it leaves behind.
    """
    _plan(db, 5001, is_current_version=False)
    v2 = _activatable(db, 5002, parent_plan_id=5001, version_number=1.1)
    for d in (1, 2):
        _task(db, 5001, days=d)
    done = _task(db, 5001, days=1, status="completed").id

    calls: list[str] = []
    real_retire = TaskSchedulerService.retire_superseded_pending_tasks

    def _spy_retire(self, **kw):
        calls.append("retire")
        return real_retire(self, **kw)

    def _spy_generate(self, plan_id, commit=True):
        calls.append("generate")
        return {"tasks_created": 0}

    monkeypatch.setattr(
        TaskSchedulerService, "retire_superseded_pending_tasks", _spy_retire
    )
    monkeypatch.setattr(TaskSchedulerService, "generate_on_approval", _spy_generate)

    response = plan_approval.activate_plan(
        plan_id=v2.id, db=db, current_user=_OwningDoctor(), clinic_id=_CLINIC
    )

    assert response["success"] is True
    assert calls == ["retire", "generate"], (
        f"activation must retire the superseded tasks BEFORE generating: {calls}"
    )
    assert _ids(_tasks_of(db, 5001)) == {done}, (
        "activating the new version left the superseded version's future "
        "prescription in place"
    )


def test_versioning_itself_does_not_strip_the_live_plan(db, monkeypatch):
    """`create_new_version` yields a DRAFT; retiring there strips a live plan.

    Run the REAL versioning endpoint against a live plan with a full future
    schedule and require every task to survive. The doctor is still editing;
    the patient must keep the plan they are currently on.
    """
    live = _plan(db, 6001, status="active")
    db.add(
        PlanExercise(
            plan_id=live.id,
            clinic_id=_CLINIC,
            exercise_name="Live exercise",
            exercise_id="ortho_knee_quad_iso_sit_001",
            is_active=True,
        )
    )
    db.commit()
    scheduled = {_task(db, 6001, days=d).id for d in (1, 2, 3)}

    # If versioning ever calls the retirement path, fail loudly rather than
    # relying on the row count alone to notice.
    def _forbidden(self, **kw):  # pragma: no cover - the assertion is the point
        raise AssertionError(
            "create_new_version retired the LIVE plan's tasks; the new version "
            "is status='draft', is_approved=False and the patient would be left "
            "with nothing while the doctor is still editing"
        )

    monkeypatch.setattr(
        TaskSchedulerService, "retire_superseded_pending_tasks", _forbidden
    )

    response = plan_approval.create_new_version(
        plan_id=live.id, db=db, current_user=_OwningDoctor(), clinic_id=_CLINIC
    )

    assert _ids(_tasks_of(db, 6001)) == scheduled, (
        "the live plan's future prescription was deleted at versioning time"
    )
    draft = db.get(RehabPlan, response["new_plan_id"])
    assert draft.status == "draft" and draft.is_approved is False, (
        "the premise of the seam: versioning produces a draft, so it is not "
        "the moment at which the patient's schedule may change"
    )
    assert _tasks_of(db, draft.id) == [], "a draft must not schedule anything yet"
