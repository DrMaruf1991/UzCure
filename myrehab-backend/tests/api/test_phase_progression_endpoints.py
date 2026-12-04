"""Contract tests for /api/.../plans/{plan_id}/{evaluate-progression,advance-phase,regress-phase}.

These handlers mutate clinical state (phase number, PlanVisibilityRule,
DailyTasks) so the happy path, authorization, and state-machine error
paths all need explicit regression coverage.
"""

from types import SimpleNamespace
from typing import Optional

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id
from app.api.endpoints import phase_progression
from app.db.database import get_db
from app.models.doctor_patient import DoctorPatient
from app.models.plan_visibility import PlanVisibilityRule
from app.models.rehab_phase import RehabPhase
from app.models.rehab_plan import RehabPlan


# ── Mocks ──────────────────────────────────────────────────────────────

class _FakeQuery:
    """Query wrapper that consumes from the shared FakeDB queue for its model."""

    def __init__(self, db: "_FakeDB", model):
        self._db = db
        self._model = model

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def first(self):
        queue = self._db._queues.get(self._model)
        if not queue:
            return None
        # Pop from the shared queue so repeated db.query(M).filter(...).first()
        # calls walk through the seeded results in call order.
        return queue.pop(0)

    def all(self):
        queue = self._db._queues.get(self._model, [])
        out = list(queue)
        self._db._queues[self._model] = []
        return out


class _FakeDB:
    def __init__(self):
        # Each model maps to a shared mutable list; _FakeQuery pops from it so
        # sequential queries of the same model return different rows.
        self._queues: dict = {}
        self.committed = False
        self.rolled_back = False
        self.added: list = []

    def set_queue(self, model, items):
        """Seed .first() results for repeated queries in call order."""
        self._queues[model] = items if isinstance(items, list) else [items]

    def query(self, model):
        return _FakeQuery(self, model)

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def flush(self):
        pass

    def refresh(self, _obj):
        pass

    def rollback(self):
        self.rolled_back = True


def _doctor(user_id: int = 10):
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
    app.include_router(phase_progression.router, prefix="/api")

    def _db_dep():
        yield db

    def _clinic_dep():
        return clinic_id

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_clinic_id] = _clinic_dep
    for dep in _get_verified_doctor_deps(phase_progression.router):
        app.dependency_overrides[dep] = lambda: doctor or _doctor()

    return TestClient(app)


def _plan(plan_id: int = 1, patient_id: int = 100, clinic_id: int = 1, current_phase: int = 1):
    return SimpleNamespace(
        id=plan_id,
        patient_id=patient_id,
        clinic_id=clinic_id,
        current_phase_number=current_phase,
        is_approved=True,
        status="active",
    )


def _phase(plan_id: int, phase_number: int, *, is_current: bool = False, name: Optional[str] = None,
           exit_criteria: Optional[str] = None, regression_criteria: Optional[str] = None):
    return SimpleNamespace(
        plan_id=plan_id,
        phase_number=phase_number,
        phase_name=name or f"Phase {phase_number}",
        is_current=is_current,
        completed_at=None,
        started_at=None,
        exit_criteria=exit_criteria,
        regression_criteria=regression_criteria,
    )


def _dp_relation(plan_id: int, doctor_id: int, patient_id: int, clinic_id: int = 1):
    return SimpleNamespace(
        doctor_id=doctor_id,
        patient_id=patient_id,
        clinic_id=clinic_id,
        status="active",
    )


# ── Tests ──────────────────────────────────────────────────────────────

class TestAdvancePhase:
    """POST /plans/{plan_id}/advance-phase"""

    def test_advances_to_next_phase_and_logs_scheduler_result(self, monkeypatch):
        plan = _plan(plan_id=1, patient_id=100, current_phase=1)
        current_phase = _phase(1, 1, is_current=True)
        next_phase = _phase(1, 2)

        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [current_phase, next_phase])
        db.set_queue(PlanVisibilityRule, [None])  # will create one

        # Stub TaskSchedulerService so no DB work runs
        from app.services import task_scheduler

        class _FakeScheduler:
            def __init__(self, *_a, **_k): pass

            def regenerate_after_phase_change(self, plan_id):
                return {"plan_id": plan_id, "tasks_created": 7, "tasks_deleted": 3}

        monkeypatch.setattr(task_scheduler, "TaskSchedulerService", _FakeScheduler)

        client = _build_client(db)
        response = client.post("/api/plans/1/advance-phase")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["message"].startswith("Advanced")
        assert body["current_phase"] == "Phase 2"
        # Task regeneration outcome is echoed for observability
        assert body["task_regeneration"]["tasks_created"] == 7
        assert body["task_regeneration"]["tasks_deleted"] == 3

        # Phase mutations happened
        assert current_phase.is_current is False
        assert next_phase.is_current is True
        assert plan.current_phase_number == 2
        assert db.committed

    def test_rejects_when_plan_outside_clinic(self):
        db = _FakeDB()
        db.set_queue(RehabPlan, [None])  # clinic filter → nothing found

        client = _build_client(db)
        response = client.post("/api/plans/999/advance-phase")
        assert response.status_code == 404

    def test_rejects_when_doctor_not_assigned_to_patient(self):
        plan = _plan(plan_id=1, patient_id=100)
        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [None])  # not assigned

        client = _build_client(db)
        response = client.post("/api/plans/1/advance-phase")
        assert response.status_code == 403

    def test_rejects_when_on_final_phase(self):
        plan = _plan(plan_id=1, patient_id=100, current_phase=3)
        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        # current phase exists, next phase does not
        db.set_queue(RehabPhase, [_phase(1, 3, is_current=True), None])

        client = _build_client(db)
        response = client.post("/api/plans/1/advance-phase")
        assert response.status_code == 400

    def test_scheduler_failure_rolls_back_phase_change(self, monkeypatch):
        """A phase change must not commit without synchronized patient tasks."""
        plan = _plan(plan_id=1, patient_id=100, current_phase=1)
        current_phase = _phase(1, 1, is_current=True)
        next_phase = _phase(1, 2)

        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [current_phase, next_phase])
        db.set_queue(PlanVisibilityRule, [None])

        from app.services import task_scheduler

        class _BadScheduler:
            def __init__(self, *_a, **_k): pass
            def regenerate_after_phase_change(self, plan_id):
                raise RuntimeError("db died")

        monkeypatch.setattr(task_scheduler, "TaskSchedulerService", _BadScheduler)

        client = _build_client(db)
        response = client.post("/api/plans/1/advance-phase")

        assert response.status_code == 503
        assert response.json()["detail"] == (
            "Phase change could not be synchronized with patient instructions."
        )
        assert db.committed is False
        assert db.rolled_back is True


class TestRegressPhase:
    """POST /plans/{plan_id}/regress-phase?reason=..."""

    def test_regresses_to_previous_phase(self, monkeypatch):
        plan = _plan(plan_id=1, patient_id=100, current_phase=2)
        current_phase = _phase(1, 2, is_current=True)
        prev_phase = _phase(1, 1)

        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [current_phase, prev_phase])
        db.set_queue(PlanVisibilityRule, [None])

        # Stub audit logger + scheduler
        from app.services import audit_logger, task_scheduler
        monkeypatch.setattr(audit_logger, "log_audit_event", lambda **kw: None)

        class _FakeScheduler:
            def __init__(self, *_a, **_k): pass
            def regenerate_after_phase_change(self, plan_id):
                return {"plan_id": plan_id, "tasks_created": 4, "tasks_deleted": 2}

        monkeypatch.setattr(task_scheduler, "TaskSchedulerService", _FakeScheduler)

        client = _build_client(db)
        response = client.post("/api/plans/1/regress-phase", params={"reason": "pain flare"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["reason"] == "pain flare"
        assert body["current_phase"] == "Phase 1"

        assert current_phase.is_current is False
        assert prev_phase.is_current is True
        assert plan.current_phase_number == 1

    def test_rejects_regression_from_phase_one(self):
        plan = _plan(plan_id=1, patient_id=100, current_phase=1)
        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [_phase(1, 1, is_current=True)])

        client = _build_client(db)
        response = client.post("/api/plans/1/regress-phase", params={"reason": "bad form"})
        assert response.status_code == 400

    def _regress_setup(self, monkeypatch):
        plan = _plan(plan_id=1, patient_id=100, current_phase=2)
        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [_phase(1, 2, is_current=True), _phase(1, 1)])
        db.set_queue(PlanVisibilityRule, [None])

        from app.services import audit_logger, task_scheduler
        monkeypatch.setattr(audit_logger, "log_audit_event", lambda **kw: None)

        class _FakeScheduler:
            def __init__(self, *_a, **_k): pass
            def regenerate_after_phase_change(self, plan_id):
                return {"plan_id": plan_id, "tasks_created": 4, "tasks_deleted": 2}

        monkeypatch.setattr(task_scheduler, "TaskSchedulerService", _FakeScheduler)
        return _build_client(db)

    def test_regress_reason_in_json_body_is_accepted(self, monkeypatch):
        client = self._regress_setup(monkeypatch)
        response = client.post("/api/plans/1/regress-phase", json={"reason": "pain flare"})
        assert response.status_code == 200, response.text
        assert response.json()["reason"] == "pain flare"

    def test_regress_without_reason_is_refused(self, monkeypatch):
        client = self._regress_setup(monkeypatch)
        assert client.post("/api/plans/1/regress-phase").status_code == 422
        assert client.post("/api/plans/1/regress-phase", json={"reason": "  "}).status_code == 422

    def test_scheduler_failure_rolls_back_regression_and_audit(self, monkeypatch):
        plan = _plan(plan_id=1, patient_id=100, current_phase=2)
        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [_phase(1, 2, is_current=True), _phase(1, 1)])
        db.set_queue(PlanVisibilityRule, [None])

        from app.services import task_scheduler

        class _BadScheduler:
            def __init__(self, *_a, **_k): pass
            def regenerate_after_phase_change(self, _plan_id):
                raise RuntimeError("task insert failed")

        monkeypatch.setattr(task_scheduler, "TaskSchedulerService", _BadScheduler)

        response = _build_client(db).post(
            "/api/plans/1/regress-phase", params={"reason": "pain flare"}
        )

        assert response.status_code == 503
        assert db.committed is False
        assert db.rolled_back is True


class TestEvaluateProgression:
    """POST /plans/{plan_id}/evaluate-progression — read-only evaluator."""

    def test_free_text_criteria_require_clinician_review(self):
        plan = _plan(plan_id=1, patient_id=100, current_phase=1)
        current_phase = _phase(1, 1, is_current=True,
                               exit_criteria="pain_score <= 3, walking_distance_meters >= 50")
        next_phase = _phase(1, 2)

        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [_dp_relation(1, 10, 100)])
        db.set_queue(RehabPhase, [current_phase, next_phase])

        client = _build_client(db)
        response = client.post(
            "/api/plans/1/evaluate-progression",
            json={"pain_score": 2.0, "walking_distance_meters": 120},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["recommended_action"] == "hold"
        assert body["ready_to_advance"] is False
        assert body["confidence"] == 0
        assert body["warnings"] == ["clinician_review_required"]
        assert body["next_phase_name"] == "Phase 2"

    def test_rejects_plan_in_other_clinic(self):
        db = _FakeDB()
        db.set_queue(RehabPlan, [None])

        client = _build_client(db)
        response = client.post("/api/plans/999/evaluate-progression", json={"pain_score": 1.0})
        assert response.status_code == 404


def test_unassigned_doctor_cannot_probe_plan_approval_state():
    """Authorization must run before lifecycle validation on every endpoint."""
    cases = [
        ("/api/plans/1/evaluate-progression", {"json": {"pain_score": 1.0}}),
        ("/api/plans/1/advance-phase", {}),
        ("/api/plans/1/regress-phase", {"params": {"reason": "clinical review"}}),
    ]

    for url, request_kwargs in cases:
        plan = _plan(plan_id=1, patient_id=100)
        plan.is_approved = False
        plan.status = "draft"
        db = _FakeDB()
        db.set_queue(RehabPlan, [plan])
        db.set_queue(DoctorPatient, [None])

        response = _build_client(db).post(url, **request_kwargs)

        assert response.status_code == 403, (url, response.text)
