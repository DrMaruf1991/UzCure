"""A doctor's retry after one verification batch failed re-buys that batch only
(ledger HX L-09, R1-01; forensic probe C5).

The completed sibling batch's answer is paid for and is a function of its exact
request; resetting the whole verification layer bought it again.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry

_DONE = {"state": "complete", "attempts": 1, "call_id": 1}


def _checkpoint():
    return {
        "identity": {"job_id": "job"},
        "entries": {
            "llm:assess_patient_context:a": dict(_DONE),
            "llm:author_grounded_rehabilitation_plan:b": dict(_DONE),
            "llm:verify_complete_artifact:batch1": dict(_DONE),
            "llm:verify_complete_artifact:batch2": {
                "state": "failed", "attempts": 2, "error_type": "LLMTimeoutError",
            },
            "retry:verify_complete_artifact": {"key": "llm:verify_complete_artifact:batch2"},
        },
    }


def test_a_technical_batch_failure_resets_only_that_batch():
    for code in ("PROVIDER_TIMEOUT", "CANDIDATE_TECHNICAL_FAILURE:LLM_TIMEOUT", "LLM_TRUNCATED"):
        kept, resets, _start = reset_for_retry(
            _checkpoint(), error_code=code, progress_step="verify_complete_artifact"
        )
        assert [reset["key"] for reset in resets] == ["llm:verify_complete_artifact:batch2"], code
        assert "llm:verify_complete_artifact:batch1" in kept["entries"], (
            f"{code}: the completed sibling batch would be bought again"
        )
        assert "llm:author_grounded_rehabilitation_plan:b" in kept["entries"]
