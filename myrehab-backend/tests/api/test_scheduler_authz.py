"""Authorization regression for POST /api/scheduler/generate-tasks.

Root cause guarded against: the handler accepted an optional ``patient_id`` and
forwarded it to the batch task generator with NO per-patient check, and allowed
ANY doctor to run it unscoped — i.e. fan out task generation across every
patient in every clinic (broken function-level authorization), or target an
unassigned/cross-clinic patient (IDOR). Its admin-only sibling
``/generate-tasks/background`` confirms the unscoped run is meant to be admin.

Contract pinned here:
  - unscoped (no patient_id): admin only -> 403 for a doctor.
  - scoped (patient_id): caller must have access to that patient
    (doctor needs an active assignment; the system admin is refused -- it runs
    the unscoped batch instead; app/api/deps/patient_access.py, 2026-09-29).
"""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import scheduler as scheduler_module
from app.api.deps import get_current_user, get_current_clinic_id
from app.db.database import get_db
from app.core import rate_limit


class _FakeQuery:
    def __init__(self, first_val):
        self._first = first_val

    def filter(self, *a, **k):
        return self

    def join(self, *a, **k):
        return self

    def all(self):
        return []

    def first(self):
        return self._first


class _FakeDB:
    """Returns ``assignment`` for every ``.first()`` — stands in for the
    DoctorPatient lookup inside assert_patient_access."""

    def __init__(self, assignment=None):
        self._assignment = assignment

    def query(self, *a, **k):
        return _FakeQuery(self._assignment)


class _StubScheduler:
    def __init__(self, db):
        pass

    def generate_tasks_for_date(self, target, patient_id=None):
        return {
            "date": str(target),
            "patients_processed": 0,
            "tasks_created": 0,
            "errors": [],
        }


def _client(monkeypatch, *, role, assignment=None, clinic_id=1):
    monkeypatch.setattr(rate_limit.limiter, "enabled", False)
    monkeypatch.setattr(scheduler_module, "TaskSchedulerService", _StubScheduler)

    user = SimpleNamespace(id=77, role=role, is_active=True)
    db = _FakeDB(assignment=assignment)

    app = FastAPI()
    app.state.limiter = rate_limit.limiter
    app.include_router(scheduler_module.router, prefix="/api/scheduler")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_clinic_id] = lambda: clinic_id
    return TestClient(app)


def test_doctor_cannot_run_unscoped_system_wide_generation(monkeypatch):
    client = _client(monkeypatch, role="doctor")
    resp = client.post("/api/scheduler/generate-tasks")
    assert resp.status_code == 403


def test_admin_can_run_unscoped_generation(monkeypatch):
    client = _client(monkeypatch, role="admin")
    resp = client.post("/api/scheduler/generate-tasks")
    assert resp.status_code == 200


def test_doctor_without_assignment_cannot_target_patient(monkeypatch):
    client = _client(monkeypatch, role="doctor", assignment=None)
    resp = client.post("/api/scheduler/generate-tasks", params={"patient_id": 5})
    assert resp.status_code == 403


def test_doctor_with_assignment_can_target_patient(monkeypatch):
    client = _client(monkeypatch, role="doctor", assignment=SimpleNamespace(id=1))
    resp = client.post("/api/scheduler/generate-tasks", params={"patient_id": 5})
    assert resp.status_code == 200


def test_admin_cannot_target_a_patient(monkeypatch):
    """Pinned 200 until 2026-09-29. Per-patient task generation acts on that
    patient's plan; the system admin keeps the unscoped batch (above) and is
    refused the per-patient form like any caller without a clinical relationship."""
    client = _client(monkeypatch, role="admin", assignment=None)
    resp = client.post("/api/scheduler/generate-tasks", params={"patient_id": 5})
    assert resp.status_code == 403
