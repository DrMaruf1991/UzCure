"""GET /dashboard/today carries the patient's plan and safety state, not only four counts.

`patient_dashboard.get_today` returns `PlanSlicer.get_patient_today()`, but the route
declared `response_model=DashboardTodayResponse` with only tasks/completed/total/
streak. FastAPI serializes through that model and drops every other key. Measured on
the local stack for a patient with no plan: the wire answered
`{"tasks":[],"completed":0,"total":0,"streak":0}` while the slicer had returned
`{"has_plan": false, ...}`. A held day lost `safety_hold` and its reason, so the
patient read "no tasks today" instead of "today's exercises are on hold". The
counts were schema defaults as well: the slicer never returned top-level
`completed`/`total`.

These tests serialize slicer-shaped payloads through the route's own response field,
the exact boundary where the keys were dropped.
"""

import asyncio

import pytest
from fastapi.routing import serialize_response

from app.api.endpoints import patient_dashboard


def _today_route():
    return next(r for r in patient_dashboard.router.routes if getattr(r, "path", None) == "/today")


def _wire(payload):
    return asyncio.run(
        serialize_response(field=_today_route().response_field, response_content=payload)
    )


NO_PLAN = {"has_plan": False, "message": "No active plan found"}

PAUSED = {
    "has_plan": True,
    "plan_id": 12,
    "plan_status": "paused",
    "is_paused": True,
    "pause_reason": "O-INT hospital readmission",
    "message": "Your plan is paused. Take the time you need.",
    "tasks": [],
}

HELD = {
    "has_plan": True,
    "plan_id": 12,
    "plan_status": "active",
    "is_paused": False,
    "date": "2026-09-17",
    "day_type": "exercise",
    "rest_message": None,
    "ramp_up_active": False,
    "ramp_up_day": 0,
    "ramp_up_total": 0,
    "ramp_up_note": None,
    "safety_hold": True,
    "safety_hold_reason": "O-INT systolic pressure above the prescribed limit",
    "safety_alerts": [{"type": "vitals", "severity": "high"}],
    "safety_review_update": None,
    "progress": {"total": 3, "completed": 1, "percentage": 33},
    "tasks": [],
}


def test_a_patient_without_a_plan_is_told_so():
    wire = _wire(NO_PLAN)
    assert wire["has_plan"] is False
    assert wire["message"] == "No active plan found"


def test_a_paused_plan_reaches_the_patient_as_paused():
    wire = _wire(PAUSED)
    assert (wire["has_plan"], wire["is_paused"], wire["pause_reason"]) == (
        True,
        True,
        "O-INT hospital readmission",
    )


def test_a_safety_hold_and_its_reason_reach_the_patient():
    wire = _wire(HELD)
    assert wire["safety_hold"] is True
    assert wire["safety_hold_reason"] == "O-INT systolic pressure above the prescribed limit"
    assert wire["safety_alerts"] == [{"type": "vitals", "severity": "high"}]
    assert wire["progress"] == {"total": 3, "completed": 1, "percentage": 33}


def test_counts_are_the_days_real_counts_not_schema_defaults():
    wire = _wire(HELD)
    assert (wire["total"], wire["completed"]) == (3, 1)


def test_unknown_plan_state_is_not_reported_as_false():
    # A payload that says nothing about a hold must not be serialized as "no hold".
    wire = _wire({"tasks": []})
    assert wire["safety_hold"] is None
    assert wire["has_plan"] is None
    assert wire["is_paused"] is None


@pytest.mark.parametrize(("total", "completed", "percentage"), [(0, 0, None), (4, 1, 25)])
def test_today_percentage_is_none_when_nothing_is_scheduled(total, completed, percentage):
    from app.services.plan_slicer import _today_progress

    assert _today_progress(total=total, completed=completed) == {
        "total": total,
        "completed": completed,
        "percentage": percentage,
    }
