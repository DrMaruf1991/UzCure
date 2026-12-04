"""An acute, uncertain or held case still gets a reviewable plan, and its
review state follows currency, not certainty.

LEDGER OM-89H / F§2.4 (hold): an UNCERTAIN acute finding made
hold_rather_than_spend return a hardcoded HOLD (ACUTE_RISK_UNRESOLVED), which
used to end the run with no plan.
LEDGER HX RL-2026-09-30 layer-1 gate: a layer-1 HOLD/BLOCK (the model's own,
or a blocking missing fact) ended four staging runs with no plan.
LEDGER HX RL 09-30 currency: the acute state carried certainty, not currency
(chest pain, calf swelling); its regression test was not ported to v2.

Driven through the real pipeline (bench doubles, no network).
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _assess(**changes):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        source = value["facts"][0]["source_id"]
        findings = changes.get("acute_findings")
        if findings is not None:
            value["acute_findings"] = [dict(row, source_ids=[source]) for row in findings]
        for key in ("current_acute_status", "proposed_disposition"):
            if key in changes:
                value[key] = changes[key]
        if "blocking" in changes:
            value["data_quality"]["blocking_missing_facts"] = changes["blocking"]
            value["data_quality"]["missing_required_facts"] = changes["blocking"]
        return value
    return assess


def _plan(**changes):
    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": _assess(**changes)})
    return outcome


def test_an_uncertain_current_acute_finding_still_gets_a_plan_for_review():
    outcome = _plan(acute_findings=[{"rule_id": "new_symptom", "state": "UNCERTAIN", "currency": "CURRENT_UNRESOLVED"}],
                    current_acute_status="UNCERTAIN")
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.safety_review["state"] in {"DOCTOR_ATTENTION", "ACUTE_ACTIVATION_REVIEW"}
    assert outcome.artifact["plan"]["verdict"] == "caution"


@pytest.mark.parametrize("proposed", ["HOLD", "BLOCK"])
def test_a_layer_one_hold_or_block_still_gets_a_plan(proposed):
    outcome = _plan(proposed_disposition=proposed, blocking=["current stability is not stated"],
                    current_acute_status="NONE")
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.safety_review["state"] != "NORMAL"


def test_a_current_finding_holds_activation_and_a_historical_uncertain_one_does_not():
    current = _plan(acute_findings=[{"rule_id": "calf_swelling", "state": "PRESENT", "currency": "CURRENT_UNRESOLVED"}],
                    current_acute_status="CURRENT_UNRESOLVED")
    assert current.artifact is not None
    assert current.safety_review["state"] == "ACUTE_ACTIVATION_REVIEW"
    historical = _plan(acute_findings=[{"rule_id": "chest_pain", "state": "UNCERTAIN", "currency": "RESOLVED_OR_HISTORICAL"}],
                       current_acute_status="NONE")
    assert historical.artifact is not None
    assert historical.safety_review["state"] != "ACUTE_ACTIVATION_REVIEW"
