"""The published patient-history fixtures are what the host routes serve (R2).

contract/fixtures/patient/*.json are the real responses of the HOST routes, in the
tree host-integration/assemble.sh builds (host 6a240767 + v2 + the R2 patch), for
the synthetic setup of test_a_superseded_plan_is_not_executable.py: a patient whose
first plan was delivered, then replaced by a delivered revision.

  plan-history-expired.json            GET /api/plans/my/current?plan_id=<replaced plan>
  documents-list-with-expired.json     GET /api/patient/documents
  task-actions-on-expired-plan.json    POST /api/tasks/{id}/start and /complete for a
                                       task of the replaced plan a client still holds

The rows are the state the revision's delivery leaves (asserted on PostgreSQL by
test_delivering_a_revision_retires_the_replaced_plan): the replaced plan `expired`,
`is_current_version` false, delivered, with a completed task; the revision
`delivered`, current, `parent_plan_id` = the replaced plan. The delivery itself takes
pg_advisory_xact_lock and is PostgreSQL-only; the reads are served on any dialect.

Volatile values are normalized: ids to small integers (one map per id kind,
consistent across the three files), timestamps to 2026-10-06T00:00:00+00:00,
dates to 2026-10-06 and the per-request `request_id` to the zero uuid. No PHI:
the patient has no name, the diagnosis is synthetic.

    python scripts/build_patient_history_contract.py           # write (assembled tree)
    python scripts/build_patient_history_contract.py --check   # compare

This test is the --check: it regenerates and compares. Outside the assembled tree it
is skipped (the host routes are absent).
"""
from __future__ import annotations

import json
import os
import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("app.api.endpoints.patient_documents", reason="host services absent: run in the assembled tree")
pytest.importorskip("app.api.endpoints.tasks")
pytest.importorskip("app.services.task_service")

from fastapi.testclient import TestClient  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402
from app.models.clinic import Clinic  # noqa: E402
from app.models.daily_task import DailyTask  # noqa: E402
from app.models.patient import Patient  # noqa: E402
from app.models.plan_exercise import PlanExercise  # noqa: E402
from app.models.rehab_phase import RehabPhase  # noqa: E402
from app.models.rehab_plan import RehabPlan  # noqa: E402
from app.models.user import User  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "contract" / "fixtures" / "patient"
WRITE = os.environ.get("WRITE_PATIENT_HISTORY_CONTRACT") == "1"
FIXED_TIME = "2026-10-06T00:00:00+00:00"
FIXED_DATE = "2026-10-06"

_CID, _DID, _PUID, _PID = 95081, 95081, 95082, 95081
_OLD, _NEW = 95081, 95082
# The tasks' day is the `clinic_day` fixture (tests/conftest.py), read when the test runs. A module-level
# clinic_today() was read at collection: across a midnight the held task was refused for its DAY and
# task-actions-on-expired-plan.json drifted (2026-10-08 gate), although the host serves it unchanged.


@pytest.fixture
def db():
    s = SessionLocal()
    s.add(Clinic(id=_CID, name="Clinic A", slug="contract-patient-history"))
    s.add(User(id=_DID, role="doctor", is_active=True, phone_verified=True))
    s.add(User(id=_PUID, role="patient", is_active=True, phone_verified=True))
    s.flush()
    s.add(Patient(id=_PID, clinic_id=_CID, user_id=_PUID))
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        for model in (DailyTask, PlanExercise, RehabPhase):
            s.query(model).filter(model.clinic_id == _CID).delete(synchronize_session=False)
        s.query(RehabPlan).filter(RehabPlan.patient_id == _PID).delete(synchronize_session=False)
        s.query(Patient).filter(Patient.id == _PID).delete()
        s.query(User).filter(User.id.in_([_DID, _PUID])).delete(synchronize_session=False)
        s.query(Clinic).filter(Clinic.id == _CID).delete()
        s.commit()
        s.close()


@pytest.fixture
def patient_client(db):
    from app.api.deps import get_current_clinic_id, get_current_user
    from app.db.database import get_db
    from app.main import app

    def _db():
        yield db

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=_PUID, role="patient")
    app.dependency_overrides[get_current_clinic_id] = lambda: _CID
    app.dependency_overrides[get_db] = _db
    try:
        yield TestClient(app)
    finally:
        for dep in (get_current_user, get_current_clinic_id, get_db):
            app.dependency_overrides.pop(dep, None)


def _plan(db, plan_id: int, name: str, *, status: str, current: bool, version: float, created, parent=None):
    plan = RehabPlan(
        id=plan_id,
        clinic_id=_CID,
        patient_id=_PID,
        doctor_id=_DID,
        diagnosis="Synthetic condition A",
        status=status,
        is_approved=True,
        approved_at=created,
        is_current_version=current,
        version_number=version,
        planned_start_date=created,
        delivered_at=created,
        created_at=created,
        parent_plan_id=parent,
    )
    db.add(plan)
    db.flush()
    db.add(RehabPhase(plan_id=plan.id, clinic_id=_CID, phase_number=1, phase_name="P1", expected_duration_days=14))
    db.add(PlanExercise(plan_id=plan.id, clinic_id=_CID, phase_number=1, exercise_id=f"contract-{name}",
                        exercise_name=name, sets=2, reps=5, days_per_week=7, frequency="daily", is_active=True))
    db.commit()
    return plan


def _task(db, plan_id: int, status: str, day) -> DailyTask:
    exercise = db.query(PlanExercise).filter(PlanExercise.plan_id == plan_id).one()
    task = DailyTask(patient_id=_PID, clinic_id=_CID, plan_id=plan_id, plan_exercise_id=exercise.id,
                     scheduled_date=day, exercise_name=exercise.exercise_name, prescribed_sets=2,
                     prescribed_reps=5, status=status)
    db.add(task)
    db.commit()
    return task


_ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _normalize(value, ids: dict[str, dict[int, int]], key: str = ""):
    """Ids to small integers by kind, timestamps and dates to fixed values."""
    if isinstance(value, dict):
        return {k: _normalize(v, ids, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize(v, ids, key) for v in value]
    if isinstance(value, str):
        if key == "request_id":  # a fresh uuid per request
            return "00000000-0000-0000-0000-000000000000"
        if _ISO_TIME.match(value):
            return FIXED_TIME
        if _ISO_DATE.match(value):
            return FIXED_DATE
        for raw, small in ids["plan"].items():
            value = re.sub(rf"(?<!\d){raw}(?!\d)", str(small), value) if key in ("id", "download_url") else value
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        kind = {"plan_id": "plan", "superseded_by_plan_id": "plan", "parent_plan_id": "plan",
                "approved_by_id": "user", "doctor_id": "user", "patient_id": "patient",
                "task_id": "task"}.get(key)
        if kind and value in ids[kind]:
            return ids[kind][value]
    return value


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _generate(db, client, day, created) -> dict[str, str]:
    _plan(db, _OLD, "Exercise A", status="expired", current=False, version=1.0, created=created - timedelta(days=7))
    _plan(db, _NEW, "Exercise B", status="delivered", current=True, version=1.1, created=created, parent=_OLD)
    done = _task(db, _OLD, "completed", day)  # history the patient made on the first plan
    _task(db, _NEW, "pending", day)  # delivery materialised the revision's day
    held = _task(db, _OLD, "pending", day)  # a replaced plan's task id a client may still hold

    plan = client.get(f"/api/plans/my/current?plan_id={_OLD}")
    documents = client.get("/api/patient/documents")
    start = client.post(f"/api/tasks/{held.id}/start", json={})
    complete = client.post(f"/api/tasks/{held.id}/complete", json={"completed_sets": 2, "completed_reps": 5})
    assert (plan.status_code, documents.status_code, start.status_code, complete.status_code) == (200, 200, 409, 409), (
        plan.text, documents.text, start.text, complete.text)
    db.expire_all()
    assert db.get(DailyTask, held.id).status == "pending" and db.get(DailyTask, done.id).status == "completed"

    ids = {"plan": {_OLD: 1, _NEW: 2}, "user": {_DID: 1, _PUID: 2}, "patient": {_PID: 1},
           "task": {held.id: 1}}
    return {
        "plan-history-expired.json": _dump(_normalize(
            {"request": {"method": "GET", "path": "/api/plans/my/current?plan_id=1"},
             "status_code": plan.status_code, "body": plan.json()}, ids)),
        "documents-list-with-expired.json": _dump(_normalize(
            {"request": {"method": "GET", "path": "/api/patient/documents"},
             "status_code": documents.status_code, "body": documents.json()}, ids)),
        "task-actions-on-expired-plan.json": _dump(_normalize(
            {"start": {"request": {"method": "POST", "path": "/api/tasks/1/start"},
                       "status_code": start.status_code, "body": start.json()},
             "complete": {"request": {"method": "POST", "path": "/api/tasks/1/complete"},
                          "status_code": complete.status_code, "body": complete.json()}}, ids)),
    }


def test_the_patient_history_fixtures_are_what_the_host_serves(db, patient_client, clinic_day, now_utc):
    generated = _generate(db, patient_client, clinic_day, now_utc)
    if WRITE:
        OUT.mkdir(parents=True, exist_ok=True)
        for name, text in generated.items():
            (OUT / name).write_text(text, encoding="utf-8", newline="\n")
        return
    drift = [name for name, text in generated.items()
             if not (OUT / name).exists() or (OUT / name).read_text(encoding="utf-8") != text]
    assert drift == [], "regenerate in the assembled tree: python scripts/build_patient_history_contract.py"
    assert {p.name for p in OUT.glob("*.json")} == set(generated), "a committed patient fixture no generator writes"
