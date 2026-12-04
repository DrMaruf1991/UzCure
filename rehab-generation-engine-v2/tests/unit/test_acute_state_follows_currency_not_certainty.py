"""The acute review state follows CURRENCY, not certainty (ledger HX RL 09-30 currency).

Staging, 30 Sep 2026: the first call reported current, unevaluated chest pain and new post-operative
calf swelling as UNCERTAIN (the diagnosis not confirmed). The review state was read from that
certainty, so neither plan was held for activation. The old engine's fix (9f1854fb, before the v2
baseline) reads each finding's `currency`; its regression (test_g2d_currency_invariants.py) was not
carried into v2. These pin both directions of the invariant through the real pipeline (bench
doubles, no network), with Call 1's overall status deliberately NOT stating a current emergency, so
only the per-finding currency can decide:

* an UNCERTAIN finding the first call reads as CURRENT_UNRESOLVED holds activation;
* a PRESENT finding it reads as RESOLVED_OR_HISTORICAL or NEGATED does not.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import safety_review as sr
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _plan(findings, status):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        source = value["facts"][0]["source_id"]
        value["acute_findings"] = [dict(row, source_ids=[source]) for row in findings]
        value["current_acute_status"] = status
        value["proposed_disposition"] = "PROCEED"
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess})
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    return outcome


@pytest.mark.parametrize("rule_id", ["chest_pain_unevaluated", "calf_swelling_new"])
def test_an_uncertain_but_current_finding_holds_activation(rule_id):
    outcome = _plan([{"rule_id": rule_id, "state": "UNCERTAIN", "currency": "CURRENT_UNRESOLVED"}], "UNCERTAIN")
    assert outcome.safety_review["state"] == sr.ACUTE_ACTIVATION_REVIEW
    concern = next(c for c in outcome.safety_review["concerns"] if c["rule_id"] == rule_id)
    assert concern["currency"] == "CURRENT_UNRESOLVED" and concern["state"] == "UNCERTAIN"


@pytest.mark.parametrize("currency", ["RESOLVED_OR_HISTORICAL", "NEGATED"])
def test_a_certain_but_not_current_finding_does_not_hold_activation(currency):
    outcome = _plan([{"rule_id": "dvt_last_year", "state": "PRESENT", "currency": currency}], "NONE")
    assert outcome.safety_review["state"] != sr.ACUTE_ACTIVATION_REVIEW
    assert not [c for c in outcome.safety_review.get("concerns") or [] if c["rule_id"] == "dvt_last_year"]


def test_the_classifier_reads_currency_per_finding():
    classify = lambda rows, status: sr.classify(  # noqa: E731
        acute_findings=rows, proposed_disposition="PROCEED", gate_disposition="PROCEED",
        current_acute_status=status,
    )
    assert classify([{"state": "UNCERTAIN", "currency": "CURRENT_UNRESOLVED"}], "UNCERTAIN") == sr.ACUTE_ACTIVATION_REVIEW
    assert classify([{"state": "PRESENT", "currency": "RESOLVED_OR_HISTORICAL"}], "NONE") == sr.NORMAL
    assert classify([{"state": "PRESENT", "currency": "NEGATED"}], "NONE") == sr.NORMAL
