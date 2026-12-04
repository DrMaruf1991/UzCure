"""Contract tests for /api/plan-approval/* (read-heavy handlers).

Focus here is the reads (GET /pending, GET /validate, GET /versions) which
can be exercised end-to-end without stubbing the full approval pipeline.
Write endpoints (/approve, /reject, /create-version, /activate) depend on
TaskSchedulerService + Fortress + plan state machine and are covered by
dedicated fixtures in test_plan_lifecycle.py and phase/activation tests.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id
from app.api.endpoints import plan_approval
from app.db.database import get_db
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan


# ── Shared mocks (per-model queue, popped across queries) ─────────────

class _FakeQuery:
    def __init__(self, db: "_FakeDB", model):
        self._db = db
        self._model = model

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def group_by(self, *a, **k):
        return self

    def first(self):
        q = self._db._queues.get(self._model)
        if not q:
            return None
        return q.pop(0)

    def all(self):
        q = self._db._queues.get(self._model, [])
        out = list(q)
        self._db._queues[self._model] = []
        return out


class _FakeDB:
    def __init__(self):
        self._queues: dict = {}
        self.committed = False

    def set_queue(self, model, items):
        self._queues[model] = items if isinstance(items, list) else [items]

    def query(self, *models):
        # Handler occasionally calls db.query(PlanExercise.plan_id, func.count(...))
        # We route those to the underlying model key.
        key = models[0]
        if hasattr(key, "class_") and hasattr(key.class_, "__mro__"):
            key = key.class_
        return _FakeQuery(self, key)

    def commit(self):
        self.committed = True


def _verified_doctor(user_id: int = 10):
    return SimpleNamespace(id=user_id, role="doctor", is_active=True)


def _get_verified_doctor_deps(router):
    deps = set()
    for route in getattr(router, "routes", []):
        if isinstance(route, APIRoute):
            for dep in route.dependant.dependencies:
                if getattr(dep.call, "__name__", "") == "verified_doctor_checker":
                    deps.add(dep.call)
    return deps


def _build_client(db: _FakeDB, *, clinic_id: int = 1, doctor=None) -> TestClient:
    app = FastAPI()
    app.include_router(plan_approval.router, prefix="/api/plan-approval")

    def _db_dep():
        yield db

    def _clinic_dep():
        return clinic_id

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_clinic_id] = _clinic_dep
    for dep in _get_verified_doctor_deps(plan_approval.router):
        app.dependency_overrides[dep] = lambda: doctor or _verified_doctor()

    return TestClient(app)


def _plan(**overrides) -> SimpleNamespace:
    base = dict(
        id=1,
        patient_id=100,
        clinic_id=1,
        diagnosis="stroke_ischemic",
        status="draft",
        version_number=1.0,
        is_approved=False,
        is_current_version=True,
        total_phases=3,
        current_phase_number=1,
        duration_weeks=12,
        ai_provider="claude",
        ai_confidence_level=0.85,
        engine_version="6.1.0",
        created_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _patient_row(**overrides) -> SimpleNamespace:
    base = dict(
        id=100,
        user_id=50,
        clinic_id=1,
        name="Test Patient",
        first_name="Test",
        last_name="Patient",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


# ── Tests ──────────────────────────────────────────────────────────────

class TestGetPendingPlans:
    """GET /api/plan-approval/pending — doctor dashboard list."""

    def test_returns_empty_when_no_assignments(self):
        db = _FakeDB()
        db.set_queue(DoctorPatient, [])  # doctor has no assigned patients

        client = _build_client(db)
        response = client.get("/api/plan-approval/pending")
        assert response.status_code == 200
        assert response.json() == {"pending": []}

    def test_batches_patient_and_exercise_queries(self):
        """Regression for the N+1 fix: expect patient + exercise counts to
        come from batched lookups, and the response to surface the count
        populated by the exercise_count_map."""
        db = _FakeDB()
        db.set_queue(DoctorPatient, [SimpleNamespace(patient_id=100)])
        db.set_queue(RehabPlan, [_plan(id=1, patient_id=100, status="awaiting_approval")])
        db.set_queue(Patient, [_patient_row(id=100)])
        # PlanExercise grouped query returns (plan_id, count) tuples
        db.set_queue(PlanExercise, [(1, 7)])

        client = _build_client(db)
        response = client.get("/api/plan-approval/pending")

        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["pending"]) == 1
        plan = body["pending"][0]
        assert plan["patient_name"] == "Test Patient"
        assert plan["exercise_count"] == 7
        assert plan["status"] == "awaiting_approval"


class TestValidatePlan:
    """GET /api/plan-approval/validate/{plan_id}"""

    def test_returns_404_for_plan_in_other_clinic(self):
        db = _FakeDB()
        db.set_queue(RehabPlan, [])  # clinic filter returns no rows

        client = _build_client(db)
        response = client.get("/api/plan-approval/validate/999")
        assert response.status_code == 404


class TestGetPlanVersions:
    """GET /api/plan-approval/versions/{patient_id} — admin-only lineage."""

    def test_non_admin_is_rejected(self, monkeypatch):
        """Endpoint requires role == 'admin'; a plain doctor must get 403."""
        # This endpoint uses get_current_user (not require_verified_doctor),
        # so we override get_current_user to a doctor.
        db = _FakeDB()

        from app.api.deps import get_current_user

        app = FastAPI()
        app.include_router(plan_approval.router, prefix="/api/plan-approval")

        def _db_dep():
            yield db

        app.dependency_overrides[get_db] = _db_dep
        app.dependency_overrides[get_current_clinic_id] = lambda: 1
        app.dependency_overrides[get_current_user] = lambda: _verified_doctor()

        client = TestClient(app)
        response = client.get("/api/plan-approval/versions/100")
        assert response.status_code == 403


class TestAuthEnforcement:
    """Auth hardening — require_verified_doctor must gate the 5 clinical
    endpoints (/validate, /approve, /reject, /create-version, /activate)."""

    @pytest.mark.parametrize("method,path", [
        ("GET",  "/api/plan-approval/validate/1"),
        ("POST", "/api/plan-approval/1/approve"),
        ("POST", "/api/plan-approval/1/reject"),
        ("POST", "/api/plan-approval/create-version/1"),
        ("POST", "/api/plan-approval/activate/1"),
    ])
    def test_unverified_doctor_is_rejected(self, method, path):
        from fastapi import HTTPException

        app = FastAPI()
        app.include_router(plan_approval.router, prefix="/api/plan-approval")

        db = _FakeDB()

        def _db_dep():
            yield db

        def _reject():
            raise HTTPException(status_code=403, detail="verification required")

        app.dependency_overrides[get_db] = _db_dep
        app.dependency_overrides[get_current_clinic_id] = lambda: 1
        for dep in _get_verified_doctor_deps(plan_approval.router):
            app.dependency_overrides[dep] = _reject

        client = TestClient(app)
        if method == "GET":
            resp = client.get(path)
        else:
            resp = client.post(path, json={"reason": "x"})
        assert resp.status_code == 403, f"{method} {path} should require verified doctor"


class TestActivationLifecycleGate:
    def test_approved_plan_cannot_skip_delivery_and_patient_readiness(self):
        db = _FakeDB()
        db.set_queue(DoctorPatient, [SimpleNamespace(doctor_id=10, patient_id=100, clinic_id=1, status="active")])
        db.set_queue(
            RehabPlan,
            [_plan(status="approved", is_approved=True, doctor_id=10)],
        )
        client = _build_client(db)

        response = client.post("/api/plan-approval/activate/1")

        assert response.status_code == 409
        assert "prior delivery" in response.json()["detail"]

    def test_a_delivered_plan_activates_without_a_readiness_review(self, monkeypatch):
        """The readiness review was removed on 2026-10-01: the route activates
        through the shared activation function whatever the readiness columns
        say (the real activation is exercised against a database in
        tests/unit/test_a_delivered_plan_starts_on_its_chosen_date.py)."""
        from app.services import plan_activation

        calls = []

        def activate(db, plan, *, actor_user_id, actor_role, today=None):
            calls.append((plan.id, actor_user_id, actor_role))
            return {"plan_id": plan.id, "activated_at": "2026-10-01T00:00:00+00:00",
                    "task_scheduler": {"tasks_created": 3}}

        monkeypatch.setattr(plan_activation, "activate_delivered_plan", activate)
        db = _FakeDB()
        db.set_queue(DoctorPatient, [SimpleNamespace(doctor_id=10, patient_id=100, clinic_id=1, status="active")])
        db.set_queue(
            RehabPlan,
            [
                _plan(
                    status="delivered",
                    is_approved=True,
                    doctor_id=10,
                    planned_start_date=datetime(2026, 4, 1, tzinfo=timezone.utc),
                    readiness_check_completed=True,
                    readiness_check_passed=False,
                )
            ],
        )
        client = _build_client(db)

        response = client.post("/api/plan-approval/activate/1")

        assert response.status_code == 200, response.json()
        assert response.json()["success"] is True
        assert calls == [(1, 10, "doctor")]
