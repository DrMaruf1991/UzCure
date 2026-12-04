"""GET /dashboard/today states every patient-facing fact as data, not only as English.

PlanSlicer.get_patient_today wrote its patient-facing text as English sentences:
`message` ("No active plan found", "Your plan is paused. Take the time you need."),
`ramp_up_note` ("Day 2 of 3: reduced intensity"), and `rest_message` fell back to
the English column default "Recovery day - rest is part of healing". The web
rendered them ahead of its own four-language copy, so a patient reading Uzbek saw
"Faol reja yoʻq" over "No active plan found" (measured live on preview,
2026-10-08). The web now builds every sentence from structured fields; these
tests pin the fields it needs, and pin that the legacy English fields the mobile
app may read are still sent unchanged.

Hermetic: the slicer's data reads are replaced, no database is touched.
"""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.routing import serialize_response

from app.api.endpoints import patient_dashboard
from app.core.clinic_time import clinic_today
from app.models.plan_visibility import PlanVisibilityRule
from app.models.rehab_plan import PATIENT_PAUSE_REASONS, RehabPlan
from app.services import plan_slicer
from app.services.plan_slicer import PlanSlicer

COLUMN_DEFAULT_REST = "Recovery day - rest is part of healing"


def _slicer(plan, visibility=None, tasks=(), hold=None):
    slicer = PlanSlicer(db=None)
    slicer._get_active_plan_and_rules = lambda patient_id: (plan, visibility)
    slicer.get_execution_hold = lambda patient_id, p: hold or {"hold": False, "reason": None, "alerts": []}
    slicer._latest_safety_review = lambda patient_id, plan_id: None
    slicer._get_tasks_for_date = lambda patient_id, plan_id, day: list(tasks)
    slicer._serialize_tasks = lambda items: [{"id": getattr(t, "id", 0)} for t in items]
    return slicer


def _plan(**overrides):
    values = dict(
        id=7,
        status="active",
        pause_reason=None,
        ramp_up_enabled=False,
        ramp_up_days=3,
        actual_start_date=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _wire(payload):
    route = next(r for r in patient_dashboard.router.routes if getattr(r, "path", None) == "/today")
    return asyncio.run(serialize_response(field=route.response_field, response_content=payload))


def test_no_plan_states_a_code_and_keeps_the_legacy_message():
    wire = _wire(_slicer(None).get_patient_today(1))
    assert wire["has_plan"] is False
    assert wire["message_code"] == "no_active_plan"
    assert wire["message"] == "No active plan found"  # legacy clients


@pytest.mark.parametrize("code", PATIENT_PAUSE_REASONS)
def test_a_patient_pause_reason_reaches_the_client_as_a_code(code):
    wire = _wire(_slicer(_plan(status="paused", pause_reason=code)).get_patient_today(1))
    assert (wire["is_paused"], wire["pause_reason_code"], wire["message_code"]) == (True, code, "plan_paused")
    assert wire["pause_reason"] == code  # legacy field unchanged
    assert wire["message"] == "Your plan is paused. Take the time you need."


@pytest.mark.parametrize("stored", [None, "", "Admitted to hospital"])
def test_a_pause_without_a_patient_code_has_no_code(stored):
    wire = _wire(_slicer(_plan(status="paused", pause_reason=stored)).get_patient_today(1))
    assert wire["pause_reason_code"] is None
    assert wire["pause_reason"] == stored


@pytest.mark.parametrize(
    ("stored", "authored"),
    [
        (COLUMN_DEFAULT_REST, False),
        (None, False),
        ("   ", False),
        ("Bugun dam oling, kechqurun 10 daqiqa yuring.", True),
    ],
)
def test_a_rest_day_says_whether_a_clinician_wrote_its_message(stored, authored):
    visibility = PlanVisibilityRule(plan_id=7, patient_id=1, rest_day_message=stored)
    wire = _wire(_slicer(_plan(), visibility).get_patient_today(1))
    assert wire["day_type"] == "rest"
    assert wire["rest_message"] == stored  # legacy field unchanged
    assert wire["rest_message_authored"] is authored


def test_the_rest_default_the_helper_compares_with_is_the_columns_own_default():
    default = PlanVisibilityRule.__table__.c.rest_day_message.default.arg
    assert default == COLUMN_DEFAULT_REST
    assert plan_slicer._rest_message_fields(SimpleNamespace(rest_day_message=default)) == {
        "rest_message": default,
        "rest_message_authored": False,
    }


def test_an_exercise_day_carries_no_rest_message():
    wire = _wire(_slicer(_plan(), PlanVisibilityRule(rest_day_message="x"), tasks=[SimpleNamespace(id=1, status="pending")]).get_patient_today(1))
    assert (wire["day_type"], wire["rest_message"], wire["rest_message_authored"]) == ("exercise", None, False)


@pytest.mark.parametrize(("ramp_up_days", "total"), [(5, 5), (None, 3)])
def test_ramp_up_states_day_and_total_as_numbers(ramp_up_days, total):
    start = clinic_today() - timedelta(days=1)
    plan = _plan(ramp_up_enabled=True, ramp_up_days=ramp_up_days, actual_start_date=start)
    wire = _wire(_slicer(plan, tasks=[SimpleNamespace(id=1, status="pending")]).get_patient_today(1))
    assert (wire["ramp_up_active"], wire["ramp_up_day"], wire["ramp_up_total"]) == (True, 2, total)
    # Legacy note unchanged in shape, and never "of None" again.
    assert wire["ramp_up_note"] == f"Day 2 of {total}: reduced intensity"


def test_a_safety_hold_carries_its_facts_as_structured_alerts():
    hold = {
        "hold": True,
        "reason": "Pain exceeded this patient's approved plan threshold (5/10). Contact your care team before continuing exercises.",
        "alerts": [{"type": "pain_over_plan_threshold", "severity": "RED", "value": 7, "threshold": 5, "message": "Pain 7/10"}],
    }
    wire = _wire(_slicer(_plan(), tasks=[SimpleNamespace(id=1, status="pending")], hold=hold).get_patient_today(1))
    assert wire["safety_hold"] is True
    assert wire["tasks"] == []
    alert = wire["safety_alerts"][0]
    assert (alert["type"], alert["value"], alert["threshold"]) == ("pain_over_plan_threshold", 7, 5)
    assert wire["safety_hold_reason"] == hold["reason"]  # legacy field unchanged


def test_resuming_a_plan_clears_the_patients_pause_reason():
    """A clinician pause after a resume must not inherit the patient's old reason."""
    plan = RehabPlan(status="active", pause_reason=None, pause_count=0)
    assert plan.transition_to("paused")
    plan.pause_reason = "pain_flare"  # the patient's own pause (plans.py pause_plan)
    assert plan.transition_to("active")
    assert plan.pause_reason is None
    assert plan.transition_to("paused")  # e.g. the clinician pauses (actions.py)
    assert _plan_pause_code(plan) is None


def _plan_pause_code(plan):
    return plan_slicer._pause_reason_code(plan)


def test_the_pause_endpoint_accepts_exactly_the_shared_codes():
    import inspect

    from app.api.endpoints import plans

    source = inspect.getsource(plans.pause_plan)
    assert "valid_reasons = list(PATIENT_PAUSE_REASONS)" in source
