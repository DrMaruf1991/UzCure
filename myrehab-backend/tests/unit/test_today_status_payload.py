from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints.today_tasks import get_today_status


class _FakeQuery:
    def __init__(self, first_result=None, count_result=0):
        self._first_result = first_result
        self._count_result = count_result

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        # The patient's plan is read through current_plans, which orders it (R2).
        return self

    def first(self):
        return self._first_result

    def count(self):
        return self._count_result


class _FakeDB:
    def __init__(self, patient=None, plan=None, exercise_count=0):
        self.patient = patient
        self.plan = plan
        self.exercise_count = exercise_count

    def query(self, model):
        name = getattr(model, "__name__", "")
        if name == "Patient":
            return _FakeQuery(first_result=self.patient)
        if name == "RehabPlan":
            return _FakeQuery(first_result=self.plan)
        if name == "PlanExercise":
            return _FakeQuery(count_result=self.exercise_count)
        return _FakeQuery()


def test_today_status_returns_legacy_and_nested_task_fields() -> None:
    db = _FakeDB(
        patient=SimpleNamespace(id=7),
        plan=SimpleNamespace(id=10, is_approved=True, status="active"),
        exercise_count=12,
    )

    payload = get_today_status(
        plan_id=10,
        db=db,
        current_user=SimpleNamespace(id=50, role="patient"),
        clinic_id=1,
    )

    assert payload["status"] == "ok"
    assert payload["tasks"]["plan_ready"] is True
    assert payload["tasks"]["tasks_total"] == 12
    assert payload["plan_ready"] is True
    assert payload["tasks_total"] == 12


def test_today_status_returns_safe_empty_payload_when_plan_missing() -> None:
    db = _FakeDB(plan=None)

    payload = get_today_status(
        plan_id=999,
        db=db,
        current_user=SimpleNamespace(id=1, role="doctor"),
        clinic_id=1,
    )

    assert payload["status"] == "ok"
    assert payload["tasks"]["plan_ready"] is False
    assert payload["message"] == "No active plan found"


def test_today_status_raises_for_missing_patient_profile() -> None:
    db = _FakeDB(patient=None)

    with pytest.raises(HTTPException) as exc:
        get_today_status(
            plan_id=10,
            db=db,
            current_user=SimpleNamespace(id=99, role="patient"),
            clinic_id=1,
        )

    assert exc.value.status_code == 404

