"""Approved clinical disclosures survive the endpoint and response serialization.

reassessment and omitted_sections reach the patient. uncertainty is doctor-facing
and is withheld from patients: it is always [] on the wire (D7, 2026-10-24).
"""

import pytest

from app.api.endpoints import plans
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.schemas.plan import ActivePlanResponse
from tests.integration.test_patient_plan_endpoints import (
    _FakeDB,
    _make_patient,
    _make_plan,
    _make_user,
)


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("empty", [False, True])
def test_approved_disclosures_survive_endpoint_and_wire_without_changing_phase_visibility(
    nested, empty
):
    disclosures = {
        "reassessment": []
        if empty
        else ["Review the transfer baseline / Повторная оценка / Qayta baholash / Қайта баҳолаш"],
        "uncertainty": [] if empty else ["Walking tolerance has not been established."],
        "omitted_sections": []
        if empty
        else [{"section": "Supplements", "reason": "No supported patient indication."}],
    }
    raw = {
        **disclosures,
        "phases": [
            {"phase_number": 1, "goal": "Current approved goal"},
            {"phase_number": 2, "goal": "Future withheld goal"},
        ],
    }
    plan = _make_plan(plan_id=1, status="active", is_approved=True)
    plan.ai_raw_response = {"rehabilitation_plan": raw} if nested else raw
    plan.current_phase_number = 1
    db = _FakeDB()
    db.set_result(Patient, [_make_patient()])
    db.set_result(RehabPlan, [plan])
    db.set_result(PlanExercise, [])
    result = plans.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)
    wire = ActivePlanResponse.model_validate(result).model_dump()
    for key, expected in disclosures.items():
        if key == "uncertainty":
            expected = []
        assert wire["plan"].get(key) == expected
    assert wire["plan"]["phases"][0]["goal"] == "Current approved goal"
    assert wire["plan"]["phases"][1]["locked"] is True
    assert "goal" not in wire["plan"]["phases"][1]
