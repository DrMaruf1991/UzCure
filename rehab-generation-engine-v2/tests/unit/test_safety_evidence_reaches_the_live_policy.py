"""C3-2 / PL-1: a pain limit must have a path to a source under the live policy.

The author and verifier refuse any pain limit or numeric safety limit that
neither the record nor a supplied passage gives (llm_functions author prompt
and SAFETY LEAVES). The only instruction that asks Call 1 to retrieve such a
passage is the exercise-safety question. Under the staging draft policy
(`external_search_mode: required_only`) `_assessment_prompt` spliced that
question out, so stop_if_pain_exceeds was null on 64 of 64 live exercises.
Offline: builds the exact prompt and schema the provider would receive.
"""
import json
from pathlib import Path

from app.features.plan_generation.application.llm_functions import (
    ASSESS_PATIENT_CONTEXT_PROMPT,
    plan_tool_schema,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.execution_contract import ExecutionContract

_STAGING = Path(__file__).resolve().parents[2] / "policy_bundles" / "uzcure-rehab-policy-2026-10-03.staging.json"


def _staging_prompt() -> str:
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline

    pipeline = _pipeline(SchemaDrivenProvider())
    bundle = bundle_from_payload(json.loads(_STAGING.read_text(encoding="utf-8")))
    pipeline._execution = ExecutionContract.from_bundle(bundle)
    assert pipeline._execution.minimum_evidence and pipeline._execution.explicit_need_states
    return pipeline._assessment_prompt()


def test_the_live_policy_prompt_still_asks_the_safety_domain_questions():
    # B2B: the minimum-evidence splice keeps the per-domain safety paragraph.
    prompt = _staging_prompt()
    assert "SAFETY DOMAINS. In safety_domain_relevance write one row for EVERY safety" in prompt
    assert "warning signs for stopping or holding\nan exercise" in prompt


def test_the_typed_policy_says_a_safety_domain_question_is_always_searched():
    # Under typed-v1 CLINICAL_EVIDENCE_GAP + REQUIRED is dispatched, and the one
    # question per relevant safety domain whatever its state (route_needs always_search).
    prompt = _staging_prompt()
    assert (
        "except the one question for each safety domain you mark relevant, which is always searched"
        in prompt
    )


def test_the_safety_question_is_not_limited_to_proceed():
    # A HOLD is converted into an authored plan with a review state
    # (safety_review.py), so a held case needs the safety evidence most.
    assert "When you propose PROCEED, include one REQUIRED" not in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "Whatever\ndisposition you propose, for each relevant domain" in ASSESS_PATIENT_CONTEXT_PROMPT


def test_the_pain_limit_field_states_the_sourcing_rule_the_verifier_enforces():
    schema = json.dumps(plan_tool_schema(), ensure_ascii=False)
    assert "where a specific limit is clinically indicated" not in schema
    assert "record or a supplied evidence passage states" in schema
