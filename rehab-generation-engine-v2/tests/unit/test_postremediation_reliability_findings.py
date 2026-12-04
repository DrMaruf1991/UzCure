"""Independent audit findings exercised through the candidate boundaries."""
from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.candidate_pipeline import LayerCallFailed
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider, recovery_request
from app.features.plan_generation.infrastructure.openai_provider import _effective_deadline_s
from tests.bench import candidate_hooks
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep, request
from tests.unit.test_candidate_final_plan_contract import run
from tests.unit.test_candidate_three_stage_pipeline import _pipeline


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_structurally_unrepairable_plan_path_does_not_purchase_prose_repair():
    def author(req, value):
        result = candidate_hooks.author(req, value)
        result["statements"].append({"claim_path": "unresolvable.selector", "text": "A rejected unresolvable selector",
            "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "fixture"}, "support_state": "SUPPORTED"})
        return result
    def verify(req, value):
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == "unresolvable.selector":
                row.update(verdict="REGISTRY_MISMATCH", repairable=True, reason_codes=["dose"])
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-06). The property here is that a
    # structurally unrepairable path buys NO prose repair - asserted below on the
    # provider's own calls. Discarding the generation for it is the separate
    # defect measured on staging jobs 69b21fb8, 949ed742, 4ac2b65d and c10bdae3.
    assert outcome.withheld_paths, "the unrepairable path is withheld"
    assert not outcome.repair_used
    assert sum(call.tool_name == "repair_rejected_artifact_paths" for call in provider.calls) == 0


@pytest.mark.parametrize("count", [7, 30])
def test_generation_contract_preserves_domain_allowed_exercise_count(count):
    def author(req, value):
        result = candidate_hooks.author(req, value)
        original = result["plan"]["phases"][0]["exercises"][0]
        result["plan"]["phases"][0]["exercises"] = [copy.deepcopy(original) for _ in range(count)]
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert outcome.disposition == "PROCEED"
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == count
    assert sum(call.tool_name == "author_grounded_rehabilitation_plan" for call in provider.calls) == 1


@pytest.mark.parametrize("invalid_fact_quote", [False, True])
def test_identifier_echo_in_acute_detail_never_enters_public_projection(invalid_fact_quote):
    def assess(req, value):
        result = candidate_hooks.assess(req, value)
        fact = copy.deepcopy(result["facts"][0])
        # An identifier fact (category code `identifier`) under the quarantined field.
        fact.update(category="identifier", field="patient_identifier", value="Walking", source_quote="Walking")
        result["facts"].append(fact)
        if invalid_fact_quote:
            result["facts"][0]["source_quote"] = "Not a contiguous supplied quote"
        result["field_classifications"].append({"field": "patient_identifier", "classification": "DIRECT_IDENTIFIER"})
        result["acute_findings"][0].update(state="PRESENT", hold_details={
            "patient_specific_concern": {"text": "Walking needs assessment", "source_id": "case_history", "source_quote": "Walking"},
            "supporting_evidence": [], "urgency": None, "required_action": None,
            "reassessment_criteria": [],
        })
        result["proposed_disposition"] = "HOLD"
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "assess_patient_context": assess})
    # NEVER-FAIL d6 (B2B): the echo is redacted before any projection or dispatch
    # and the run goes on; the identifier still enters no public projection.
    assert outcome.disposition != "BLOCK", (outcome.failure, outcome.findings[-3:])
    assert any(f.get("kind") == "privacy_residual_identifier_redacted" for f in outcome.findings)
    assert "Walking" not in json.dumps(outcome.findings)
    assert "Walking" not in json.dumps(outcome.clinical_hold_details, default=str)
    assert outcome.privacy_quarantined == ["patient_identifier"]


@pytest.mark.asyncio
async def test_a_malformed_verifier_envelope_retains_its_billed_call():
    """Was: a malformed SECOND verifier envelope retains the completed batch calls.
    VERIFY is one request (owner, 2026-10-09: exactly three paid calls), 121
    claims included; when its envelope is malformed the layer fails typed and
    the billed call is still recorded, never dropped."""
    from tests.unit.test_candidate_verification_capacity import CapacityProvider
    class Malformed(CapacityProvider):
        async def call_with_tool(self, req):
            answer = await super().call_with_tool(req)
            return replace(answer, tool_input={"verdicts": []})
    provider = Malformed()
    pipe = _pipeline(provider)
    claims = [{"claim_path": f"statements.{i}", "text": f"Distinct {i}", "provenance": {}} for i in range(121)]
    with pytest.raises(LayerCallFailed) as caught:
        await pipe._verify(statements=claims, assessment={}, pack=[], target_language="en", signal=CaseSignal(claim_count=121))
    assert len(provider.requests) == 1
    assert len(getattr(caught.value, "completed_calls", [])) == 1


def test_actual_default_provider_ceiling_does_not_clamp_candidate_deadlines():
    # The leaf ceiling is derived from the attempt deadline (decision D-1).
    from app.features.plan_generation.application.dispatch_budget import routed_leaf_ceiling_seconds

    ceiling = routed_leaf_ceiling_seconds()
    budgets = [request().deadline_s, recovery_request(request(), 1).deadline_s, recovery_request(request(), 2).deadline_s]
    assert ceiling >= max(budgets)
    assert [_effective_deadline_s(value, ceiling) for value in budgets] == budgets


def test_timeout_at_absolute_candidate_ceiling_does_not_purchase_same_budget_again():
    """AT the cap, whatever the cap is. This pinned the literal 300, so raising
    MAX_CALL_DEADLINE_S to the measured 450 quietly turned it into a test of a
    deadline that is no longer the ceiling — and it passed by buying two more
    calls, which is the exact behaviour it exists to forbid."""
    # The cap is the routed leaf's ceiling, the attempt deadline (decision D-1).
    from app.features.plan_generation.application.dispatch_budget import routed_leaf_ceiling_seconds

    provider = SequenceProvider(TimeoutError(), TimeoutError(), TimeoutError())
    with pytest.raises(TimeoutError):
        asyncio.run(
            CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(
                replace(request(), deadline_s=routed_leaf_ceiling_seconds(), routing_tier="frontier")
            )
        )
    assert len(provider.requests) == 1
