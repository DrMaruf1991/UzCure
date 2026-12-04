"""A clinically held case reaches verification as a PROCEEDING run, and its
rejected claims are withheld like any other.

LEDGER HX E-14: candidate_pipeline kept a "repair while HOLD" branch. Since a
clinical HOLD/BLOCK becomes PROCEED with its review state before authoring
(generate broadly, warn precisely), the branch could not run; it is removed.
Under the three-call contract (owner, 2026-10-09) no case buys a repair: a held
case whose verifier refuses a leaf makes exactly the three calls, the refused
leaf is withheld for the doctor, and the plan carries the review state.
"""

from __future__ import annotations


import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_a_held_case_withholds_its_refused_claim_and_keeps_its_review_state():
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["proposed_disposition"] = "HOLD"
        value["data_quality"]["blocking_missing_facts"] = ["current stability is not stated"]
        value["data_quality"]["missing_required_facts"] = ["current stability is not stated"]
        return value

    refused = []

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        row = value["verdicts"][0]
        row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["X"],
                   support_in_context=True, repair_instruction="cite the fact")
        refused.append(row["claim_path"])
        return value

    outcome, provider = run({**candidate_hooks.HOOKS, "assess_patient_context": assess,
                             "verify_complete_artifact": verify})
    stages = [call.stage for call in provider.calls]
    assert stages == ["assess_patient_context", "author_grounded_rehabilitation_plan",
                      "verify_complete_artifact"], stages
    assert outcome.artifact is not None
    assert outcome.safety_review["state"] != "NORMAL"
    assert refused[0] in outcome.withheld_paths
    assert not outcome.repair_used


def test_no_branch_handles_a_repair_under_a_non_proceeding_disposition():
    """The removed branch stays removed: a disposition other than PROCEED never
    reaches the repair, so no code may pretend to handle it there."""
    from tests.pipeline_source import pipeline_source

    source = pipeline_source()
    assert 'if repaired and outcome.disposition != "PROCEED":' not in source
    assert 'if repair and outcome.disposition == "PROCEED":' not in source
