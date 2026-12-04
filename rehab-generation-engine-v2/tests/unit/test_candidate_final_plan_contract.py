"""Numeric prose cannot silently become a different final clinical dose."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import no_authored_content

CASE = "Adult after knee surgery. Walking with a frame and clinically stable."


def run(hooks):
    provider = SchemaDrivenProvider(hooks=hooks)
    async def no_sleep(_):
        pass
    pipe = CandidatePipeline(llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = asyncio.run(pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"]))
    return outcome, provider


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


@pytest.mark.parametrize("malformed", ["less than 60", "60-90", "as tolerated"])
def test_a_malformed_numeric_author_response_ends_typed_before_the_verifier(malformed):
    """Was: ... recovers before the verifier (a second authoring request). The
    author's one call returned prose where the schema needs a number: nothing
    re-authors it and nothing coerces it. The job ends typed (invalid_json)
    with no authored content, and the verifier never sees the value."""
    authored = 0
    seen_verifier_values = []
    def author(req, value):
        nonlocal authored
        value = candidate_hooks.author(req, value)
        authored += 1
        value["plan"]["phases"][0]["exercises"][0]["rest_seconds"] = malformed
        return value
    def verify(req, value):
        payload = json.loads(req.user_message)
        seen_verifier_values.append(payload["shared_context"]["plan"]["phases"][0]["exercises"][0]["rest_seconds"])
        return candidate_hooks.verify(req, value)
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author,
                             "verify_complete_artifact": verify})
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "invalid_json"
    assert no_authored_content(outcome.artifact)
    assert authored == 1
    assert seen_verifier_values == []
    assert [call.stage for call in provider.calls] == ["assess_patient_context",
        "author_grounded_rehabilitation_plan"]


def test_a_verifier_refused_numeric_leaf_is_withheld_never_repaired_or_coerced():
    """Was: a prose repair of a numeric plan path is withheld, not coerced. No
    repair is bought: the refused leaf is withheld for the doctor, which empties
    its phase; the phase is the doctor's to complete (ledger HX L-06)."""
    def verify(req, value):
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="REGISTRY_MISMATCH", repairable=True, reason_codes=["dose"])
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    assert outcome.artifact is not None
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["plan"]["phases"][0]["exercises"] == []
    assert "phases.0.exercises.0" in outcome.withheld_paths
    assert any(f.get("kind") == "phase_exercises_awaiting_doctor" for f in outcome.findings)
    assert not outcome.repair_used
    assert [call.stage for call in provider.calls] == ["assess_patient_context",
        "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


def test_final_body_schema_is_rechecked_after_postprocessing(monkeypatch):
    import app.features.plan_generation.application.candidate_pipeline as module
    real_prune = module.prune_plan
    def wrong_type_after_verification(plan, paths):
        result = real_prune(plan, paths)
        result["phases"][0]["exercises"][0]["rest_seconds"] = "less than 60"
        return result
    monkeypatch.setattr(module, "prune_plan", wrong_type_after_verification)
    outcome, provider = run(candidate_hooks.HOOKS)
    assert no_authored_content(outcome.artifact)
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert len(provider.calls) == 3
