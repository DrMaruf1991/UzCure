"""Progression criteria cite their source or are marked unsourced.

LEDGER HX F8c, owner decision (ledger/decisions.md, 2026-10-04): "Progression
criteria stay prose but must cite their source or be marked unsourced". A
phase's `progression_criteria` — the rule for advancing the patient — was
delivered as prose with nothing telling the doctor whether any source stood
behind it: no statement cited it, the server asked the verifier about the
leaf with no support, and a verdict on unsupported prose looked exactly like
a verdict on cited prose.

The server now reads the admitted support of every delivered
`phases.N.progression_criteria` leaf: with no cited source (evidence,
registry, patient or clinician fact) it is named in a
PROGRESSION_CRITERIA_UNSOURCED finding for the doctor. No progression rule,
threshold or template is introduced.
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _with_criteria(cite: bool):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["phases"][0]["progression_criteria"] = "Advance when the stated goal is met."
        if cite:
            fact = candidate_hooks._supplied_ids(req)[0]
            value["statements"].append({
                "claim_path": "phases.0.progression_criteria",
                "text": "The advancement criterion follows the documented goal.",
                "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": fact},
                "support_state": "SUPPORTED",
            })
        return value
    return author


def _unsourced(outcome):
    return [f for f in outcome.findings if f.get("kind") == "progression_criteria_unsourced"]


def test_uncited_progression_criteria_are_marked_unsourced():
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _with_criteria(False)})
    assert outcome.artifact is not None
    marked = _unsourced(outcome)
    assert marked and marked[0]["paths"] == ["phases.0.progression_criteria"]


def test_cited_progression_criteria_are_not_marked():
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _with_criteria(True)})
    assert outcome.artifact is not None
    assert outcome.artifact["plan"]["phases"][0].get("progression_criteria")
    assert not _unsourced(outcome)
