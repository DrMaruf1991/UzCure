"""EV-6, C4-6, C4-7, DPB-6, C6-3, C1-2: one truthful classification per failure.

The class names what kind of fault it was, `retryable` says whether a retry of
THIS job can change the outcome, and the retry resets the layer whose output
decided the failure. No provider is called: errors are injected around the
recorded-response bench pipeline.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.dispatch_budget import GenerationDeadlineReached
from app.features.plan_generation.application.technical_failure import (
    MESSAGES,
    technical_failure_summary,
)
from app.features.plan_generation.domain.errors import LLMTimeoutError
from app.features.plan_generation.domain.progress_steps import PROGRESS_STEPS
from app.features.plan_generation.infrastructure import candidate_checkpoint as ck
from app.features.plan_generation.policy import failure_policy as fp
from app.services import generation_episode
from app.services.generation_episode import FAILURE_TRANSIENT, class_for_code, public_failure
from app.services.llm_error_classifier import ProviderFailureKind, classify_provider_failure
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep
from tests.unit.test_candidate_three_stage_pipeline import CASE, _pipeline

TECHNICAL_KINDS = [k for k in fp.FailureKind if fp.decide(k, "x").outcome == "TECHNICAL_FAILURE"]
# Read by attribute so this file also runs (and fails per test) on a tree
# without the table, which is how the failing-before direction is measured.
CANDIDATE_TECHNICAL_KINDS = getattr(generation_episode, "CANDIDATE_TECHNICAL_KINDS", {})


@pytest.mark.parametrize("kind", TECHNICAL_KINDS, ids=lambda k: k.value)
def test_every_failure_kind_has_one_truthful_class(kind):
    """The runner writes CANDIDATE_TECHNICAL_FAILURE:<kind>. Each must be
    stated, never inherited from the bare family's TRANSIENT."""
    assert kind.value.upper() in CANDIDATE_TECHNICAL_KINDS
    code = f"CANDIDATE_TECHNICAL_FAILURE:{kind.value}"
    expected_class, expected_retry = CANDIDATE_TECHNICAL_KINDS[kind.value.upper()]
    assert class_for_code(code) == expected_class
    assert public_failure("failed", code) == ("technical", expected_retry)


@pytest.mark.parametrize("kind", [
    "evidence_unavailable", "claim_unverified", "invalid_json", "output_truncated",
    "verifier_omitted_claim", "unknown_id_referenced", "repair_failed",
])
def test_a_decision_on_model_output_is_not_called_transient(kind):
    """EV-6: staging a0ec0a4d (`evidence_unavailable` after three paid calls,
    no provider fault) was classed transient through the family fallback."""
    assert class_for_code(f"CANDIDATE_TECHNICAL_FAILURE:{kind}") != FAILURE_TRANSIENT


@pytest.mark.parametrize("kind", [
    "local_runtime_failure", "policy_bundle_unusable", "context_capacity",
    "registry_pool_empty", "source_preparation_unresolved", "unknown_privacy_classification",
])
def test_a_deterministic_stop_offers_no_retry(kind):
    assert public_failure("failed", f"CANDIDATE_TECHNICAL_FAILURE:{kind}") == ("technical", False)


def test_an_unclassified_kind_is_unknown_not_transient_weather():
    code = "CANDIDATE_TECHNICAL_FAILURE:SOMETHING_NOBODY_CLASSIFIED"
    assert class_for_code(code) is None
    assert public_failure("failed", code) == ("technical", False)


@pytest.mark.parametrize("code", sorted(MESSAGES))
def test_every_summary_code_has_a_class(code):
    assert class_for_code(code) is not None


def test_a_typed_timeout_is_reported_as_the_timeout_it_is():
    """C4-6: the call recorder raises LLMTimeoutError FROM the SDK's
    TimeoutError; the inner TimeoutError used to win as PROVIDER_TIMEOUT."""
    try:
        try:
            raise TimeoutError("sdk deadline")
        except TimeoutError as inner:
            raise LLMTimeoutError("typed", stage="author_grounded_rehabilitation_plan") from inner
    except LLMTimeoutError as typed:
        summary = technical_failure_summary(typed)
    assert summary["code"] == "LLM_TIMEOUT"
    assert class_for_code(summary["code"]) != FAILURE_TRANSIENT


@pytest.mark.asyncio
async def test_a_typed_timeout_through_the_pipeline_keeps_its_code():
    def timeout():
        try:
            raise TimeoutError("sdk deadline")
        except TimeoutError as inner:
            error = LLMTimeoutError("typed", stage="assess_patient_context")
            error.__cause__ = inner
            return error

    provider = SequenceProvider(timeout(), timeout(), timeout())
    outcome = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep)).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    # The timed-out request reached the provider: it is not bought again
    # (owner, 2026-10-09). The job ends as the doctor's draft at once, and the
    # typed code - not the inner SDK TimeoutError - is the stop's record.
    from app.features.plan_generation.application import doctor_draft

    assert len(provider.requests) == 1
    assert outcome.technical_failure["code"] == "LLM_TIMEOUT"
    assert outcome.artifact["draft"]["technical_code"] == "LLM_TIMEOUT"
    assert outcome.artifact["draft"]["cause"] == doctor_draft.AI_REQUEST_FAILED
    generated = to_generation_outcome(outcome, "en")
    assert generated.plan.findings[0].code == doctor_draft.AI_REQUEST_FAILED
    assert class_for_code("LLM_TIMEOUT") != FAILURE_TRANSIENT


@pytest.mark.asyncio
async def test_the_generation_deadline_is_named_and_resets_nothing():
    """C4-7: GENERATION_DEADLINE_REACHED was never classified; it surfaced as
    the bare family (transient), its pipeline kind as invalid_json, and a retry
    at verification re-bought the completed author call."""
    error = GenerationDeadlineReached("verify_complete_artifact: 3 s remain; nothing dispatched")
    provider = SequenceProvider(error, error, error)
    outcome = await _pipeline(CandidateRecoveryProvider(provider, sleep=no_sleep)).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    assert outcome.failure == fp.FailureKind.LLM_TIMEOUT.value
    # A bound of this job (the submission deadline is never renewed, v1188):
    # delivered as the doctor's draft, never a wait and never a failed job.
    code = outcome.technical_failure["code"]
    assert code == "GENERATION_DEADLINE_REACHED"
    assert outcome.artifact["draft"]["technical_code"] == code
    assert class_for_code(code) != FAILURE_TRANSIENT
    # A job stored failed with this code before the change stays retryable.
    assert public_failure("failed", code) == ("technical", True)
    document = {"entries": {
        "llm:assess_patient_context:a": {"state": "complete"},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete"},
    }}
    _, resets, start = ck.reset_for_retry(document, error_code=code, progress_step="verify_complete_artifact")
    assert resets == [] and start is None


def test_a_missing_model_is_configuration_not_an_account_retry():
    """DPB-6: an OpenAI 404 model_not_found became PROVIDER_AUTH_FAILURE,
    transient, with a paid Retry offered that meets the same 404."""

    class NotFound(Exception):
        status_code = 404
        body = {"error": {"type": "invalid_request_error", "code": "model_not_found"}}

    error = NotFound("The model does not exist")
    assert classify_provider_failure(error).kind is ProviderFailureKind.CAPABILITY_UNAVAILABLE
    summary = technical_failure_summary(error)
    assert summary["code"] == "PROVIDER_REQUEST_INVALID"
    assert public_failure("failed", summary["code"]) == ("technical", False)


def test_a_content_stop_after_verification_resets_the_author_on_retry():
    """C6-3: a retryable content code decided at bind_demonstrations reset
    nothing, so the retry replayed every completed answer into the same stop."""
    code = "CANDIDATE_TECHNICAL_FAILURE:MISSING_REQUIRED_FIELDS"
    assert public_failure("failed", code) == ("technical", True)
    document = {"entries": {
        "llm:assess_patient_context:a": {"state": "complete"},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete"},
        "llm:verify_complete_artifact:c": {"state": "complete"},
    }}
    planned, resets, start = ck.reset_for_retry(document, error_code=code, progress_step="bind_demonstrations")
    assert start == ck.LOGICAL_CALL_2
    assert {r["key"] for r in resets} == {
        "llm:author_grounded_rehabilitation_plan:b", "llm:verify_complete_artifact:c"}
    assert list(planned["entries"]) == ["llm:assess_patient_context:a"]
    assert ck.minimum_retry_calls(document, error_code=code, progress_step="bind_demonstrations") >= 2


def test_every_progress_step_has_a_stated_retry_reset():
    content = set(ck._PRODUCER)
    non_content = getattr(ck, "NON_CONTENT_STEPS", frozenset())
    assert not content & non_content
    assert set(PROGRESS_STEPS) == content | non_content


def test_incomplete_presentations_keep_completed_clinical_receipts():
    document = {"entries": {
        "llm:assess_patient_context:a": {"state": "complete", "call_id": 1},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete", "call_id": 2},
        "llm:verify_complete_artifact:c": {"state": "complete", "call_id": 3},
    }}
    planned, resets, start = ck.reset_for_retry(
        document, progress_step="presentations_incomplete",
    )
    assert planned == document
    assert resets == []
    assert start is None


def test_call_one_cannot_declare_a_technical_failure():
    """C1-2: the assessor reads the case, the source ids and the registry
    vocabulary; it cannot observe this system's health, and its mislabel ended
    the whole job as a non-retryable LOCAL_RUNTIME_FAILURE."""
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    schema = assessment_schema(("case",), explicit_need_states=True)
    states = schema["properties"]["evidence_queries"]["items"]["properties"]["need_state"]["enum"]
    assert "TECHNICAL_FAILURE" not in states
    with pytest.raises(ValueError):
        route_needs([{"query_id": "q", "need_state": "TECHNICAL_FAILURE", "status": "REQUIRED",
                      "reason": "r"}])


def test_complete_verification_capacity_is_a_nonretryable_validation_stop():
    assert class_for_code("VERIFICATION_CAPACITY_EXCEEDED") == generation_episode.FAILURE_VALIDATION
    assert public_failure("failed", "VERIFICATION_CAPACITY_EXCEEDED") == ("technical", False)
