"""OWNER EXPERIMENT (2026-10-16): the single_llm arm is ONE generative request plus the
shared independent verification; three_stage is untouched.

Offline, with the schema-driven test provider (no network, no cost): a single_llm
run dispatches exactly `author_complete_plan_single_request` then
`verify_complete_artifact` (2 physical calls), never ASSESS or AUTHOR; the registry
is searched from the case before the request; no literature is fetched; the same
acceptance, gates, grading, admission and verification follow; and a three_stage
run of the same case still makes its three calls in its three stages.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.generation_strategy import SINGLE_LLM, SINGLE_REQUEST_STAGE
from app.features.plan_generation.application.llm_functions import LLMFunction
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. No wound complication."
)


def _pipeline(provider, *, pool_size: int = 24) -> CandidatePipeline:
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(pool_size)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, strategy):
    return asyncio.run(_pipeline(provider).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"], generation_strategy=strategy,
    ))


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 60)
    return dict(candidate_hooks.HOOKS)


def test_single_llm_is_one_request_then_the_shared_verification(hooks):
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider, SINGLE_LLM)
    assert outcome.logical_stages == (SINGLE_REQUEST_STAGE, LLMFunction.VERIFY_COMPLETE_ARTIFACT.value), outcome.logical_stages
    assert outcome.physical_calls == 2, outcome.per_stage()
    per_stage = outcome.per_stage()
    assert per_stage[SINGLE_REQUEST_STAGE] == 1 and per_stage[LLMFunction.VERIFY_COMPLETE_ARTIFACT.value] == 1
    assert LLMFunction.ASSESS_PATIENT_CONTEXT.value not in per_stage
    assert LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value not in per_stage
    assert outcome.disposition == "PROCEED", (outcome.disposition, outcome.failure)
    # No literature was fetched for this arm (no search was even planned), and a
    # finding says why when the request named evidence questions.
    assert list(outcome.evidence_query_audit) == []
    kinds = {str(f.get("kind") or "") for f in outcome.findings}
    assert "evidence_not_retrieved_single_request" in kinds or "required_evidence_coverage_gap" not in kinds


def test_three_stage_is_unchanged_by_the_experiment(hooks):
    outcome = _run(SchemaDrivenProvider(hooks=hooks), None)
    assert outcome.logical_stages == (
        LLMFunction.ASSESS_PATIENT_CONTEXT.value,
        LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,
        LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
    )
    assert outcome.physical_calls == 3 and outcome.disposition == "PROCEED"
