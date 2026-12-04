from app.services.rehab.discharge_planning import (
    DME_BY_CONDITION,
    READINESS_CRITERIA,
    DischargePlanningService,
)


def test_discharge_planning_has_no_hardcoded_clinical_tables():
    assert READINESS_CRITERIA == {}
    assert DME_BY_CONDITION == {}


def test_discharge_plan_is_withheld_without_approved_patient_inputs():
    result = DischargePlanningService().generate_discharge_plan(body_system="CARDIAC")

    assert result["status"] == "clinician_input_required"
    assert result["generated"] is False
    assert "criteria" in result["reason"]
