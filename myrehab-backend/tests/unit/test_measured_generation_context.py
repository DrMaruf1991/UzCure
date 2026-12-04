"""Lossless verifier references and bounded repair context from the live audit."""
import copy
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    verification_claim_reference,
    with_plan_leaf_claims,
)
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

# A plain string leaf the doctor completes when it is withheld (approval_use_case._blank_required_leaves).
LEAF = "plan_metadata.diagnosis_short"
REPLACEMENT = "Right total knee arthroplasty, nine days after surgery."

@pytest.mark.parametrize("value", ["Stop and seek help.", "", 2, {"dose": 2, "laterality": "right"}, ["one", "two"]])
def test_reference_is_lossless_and_preserves_support(value):
    plan = {"test_leaf": value}
    claim = {"claim_path": "test_leaf", "server_leaf": True,
             "text": "Plan leaf as authored: " + json.dumps(value, ensure_ascii=False, sort_keys=True),
             "provenance": {"derivation_rule_id": "server:plan-leaf"},
             "support": [{"text": "Original support", "provenance": {"patient_fact_id": "fact-1"}}]}
    original = copy.deepcopy(claim)
    reference = verification_claim_reference(claim, plan)
    assert reference["plan_value_ref"] == "test_leaf"
    assert reference["support"] == claim["support"]
    assert reference["claim_path"] == claim["claim_path"]
    assert plan[reference["plan_value_ref"]] == value
    assert claim == original


@pytest.mark.parametrize("mutation", ["author", "different_value", "absent", "wrong_provenance"])
def test_nonidentical_or_nonserver_claim_is_never_compressed(mutation):
    plan = {"test_leaf": "Stop."}
    claim = with_plan_leaf_claims([], plan)[0]
    if mutation == "author":
        claim["server_leaf"] = False
    elif mutation == "different_value":
        claim["text"] = 'Plan leaf as authored: "Continue."'
    elif mutation == "absent":
        claim["claim_path"] = "missing"
    else:
        claim["provenance"] = {"derivation_rule_id": "not-the-server"}
    assert verification_claim_reference(claim, plan) is claim


def test_complete_plan_all_claims_and_patient_facts_reach_verifier(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    observed = {}
    def verify(req, value):
        payload = json.loads(req.user_message)
        plan = payload["shared_context"]["plan"]
        references = [c for c in payload["claims"] if c.get("plan_value_ref")]
        assert references
        for claim in references:
            leaf = plan
            for part in claim["plan_value_ref"].split("."):
                leaf = leaf[int(part)] if isinstance(leaf, list) else leaf[part]
            assert claim["claim_path"] == claim["plan_value_ref"]
        observed["claims"] = len(payload["claims"])
        assert payload["shared_context"]["accepted_facts"]
        return candidate_hooks.verify(req, value)
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED"
    assert observed["claims"] > 12
    assert len(provider.calls) == 3
    assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"


@pytest.mark.parametrize("second_verdict", ["SUPPORTED", "UNSUPPORTED"])
def test_string_plan_leaf_repair_uses_json_value_and_independent_recheck(monkeypatch, second_verdict):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    rounds = []
    def verify(req, value):
        payload = json.loads(req.user_message)
        rounds.append(payload)
        if len(rounds) == 2:
            assert payload["shared_context"]["plan"]["plan_metadata"]["diagnosis_short"] == REPLACEMENT
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == LEAF:
                row.update(verdict="UNSUPPORTED" if len(rounds) == 1 else second_verdict,
                           repairable=len(rounds) == 1, reason_codes=["TIMING_UNSUPPORTED"])
        return result
    def repair(req, value):
        payload = json.loads(req.user_message)
        assert payload["replacement_fields"] == {LEAF: "plan_value_json"}
        assert payload["accepted_facts"]
        from app.features.plan_generation.application.plan_value_contract import replacement_plan
        from app.features.plan_generation.application.llm_functions import GROUNDED_REHAB_PLAN_SCHEMA
        assert replacement_plan(payload["plan"], LEAF, json.dumps(REPLACEMENT),
                                allowed_paths={LEAF},
                                schema=GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]) is not None
        result = candidate_hooks.repair(req, value)
        result["patches"] = [{"claim_path": LEAF, "action": "REPLACE",
                              "plan_value_json": json.dumps(REPLACEMENT),
                              "preserved_reason_codes": ["TIMING_UNSUPPORTED"],
                              "provenance": {"channel": "DERIVED_STRUCTURE"}}]
        return result
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify,
                             "repair_rejected_artifact_paths": repair})
    assert outcome.disposition == "PROCEED"
    assert len(rounds) == 2
    assert len(outcome.logical_stages) == 3
    assert len(provider.calls) == 5
    if second_verdict == "SUPPORTED":
        assert outcome.repaired_paths == [LEAF], outcome.withheld_reasons
        assert outcome.artifact["plan"]["plan_metadata"]["diagnosis_short"] == REPLACEMENT
    else:
        assert LEAF not in outcome.repaired_paths
        assert LEAF in outcome.withheld_paths
        assert not outcome.artifact["plan"]["plan_metadata"]["diagnosis_short"]
        from app.features.plan_generation.application.approval_use_case import _blank_required_leaves
        assert LEAF in _blank_required_leaves(outcome.artifact["plan"])
    assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"
