"""A source for a dose cannot certify an independently authored route."""
from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    with_plan_leaf_claims,
)


def test_medication_dose_frequency_and_route_are_separate_verification_questions():
    plan = {"medication_schedule": [{
        "medication": "synthetic medicine", "dose": "10 mg",
        "frequency": "once daily", "instructions": "By mouth",
        "duration": "Confirm with prescriber", "dose_times": [],
    }]}
    paths = set(consequential_plan_leaves(plan))
    assert {f"medication_schedule.0.{key}" for key in (
        "medication", "dose", "frequency", "instructions", "duration",
    )} <= paths
    assert "medication_schedule" not in paths
    assert "medication_schedule.0" in paths
    assert "medication_schedule.0.dose_times" not in paths


def test_whole_row_statement_is_context_not_a_substitute_for_field_questions():
    plan = {"medication_schedule": [
        {"medication": "synthetic medicine", "dose": "10 mg", "instructions": "By mouth"},
        {"medication": "other synthetic medicine", "dose": "20 mg", "instructions": "Route unspecified"},
    ]}
    statements = [{"claim_path": "medication_schedule.0", "text": "10 mg is recorded",
                   "provenance": {"channel": "PATIENT_CONTEXT", "patient_fact_id": "fact-1"}}]
    claims = with_plan_leaf_claims(statements, plan)
    by_path = {c["claim_path"]: c for c in claims}
    assert "medication_schedule.0" in by_path
    assert by_path["medication_schedule.0.instructions"]["text"] == 'Plan leaf as authored: "By mouth"'
    assert by_path["medication_schedule.0.dose"]["text"] == 'Plan leaf as authored: "10 mg"'
    assert by_path["medication_schedule.0.instructions"]["support"]
    assert not by_path["medication_schedule.1.instructions"]["support"]
