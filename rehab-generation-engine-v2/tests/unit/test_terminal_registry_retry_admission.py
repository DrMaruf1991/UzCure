"""Live case4 retry removed every canonical exercise; replay cannot change it."""

from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    minimum_retry_calls, reset_for_retry, retry_fits_physical_budget,
)
from app.features.plan_generation.application.generation_condition import LOGICAL_CALL_2


def complete_checkpoint():
    return {"entries": {f"llm:{stage}:captured": {"state": "complete"} for stage in (
        "assess_patient_context", "author_grounded_rehabilitation_plan",
        "verify_complete_artifact", "repair_rejected_artifact_paths",
        "recheck_repaired_artifact_paths")}}


def test_final_registry_content_refusal_requires_new_author_and_independent_check():
    document = complete_checkpoint()
    args = {"error_code": "CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing",
            "progress_step": "bind_demonstrations"}
    assert minimum_retry_calls(document, **args) == 2
    planned, _, start = reset_for_retry(document, **args)
    assert start == LOGICAL_CALL_2
    assert list(planned["entries"]) == ["llm:assess_patient_context:captured"]
    assert not retry_fits_physical_budget(minimum_retry_calls(document, **args), 6)
    assert len(document["entries"]) == 5


def test_transient_final_binding_failure_can_still_resume_without_a_paid_call():
    document = complete_checkpoint()
    args = {"error_code": "DATABASE_UNAVAILABLE", "progress_step": "bind_demonstrations"}
    assert minimum_retry_calls(document, **args) == 0
    assert reset_for_retry(document, **args)[0] == document
    assert retry_fits_physical_budget(0, 6)
