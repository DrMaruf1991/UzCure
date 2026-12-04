"""Proceed or caution is the server's reading of the run, not an unruled model label.

LEDGER C8-10: the plan verdict was whatever the author wrote; with no rule for
"proceed" it wrote "caution" on 20 of 20 live plans, so the label carried no
information. The delivered verdict is now "caution" exactly when something in
the plan waits on the doctor (review state, withheld or unverified content, a
draft, a proposal, the timeline, or a finding asking for attention) and
"proceed" otherwise.
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _author_says(label):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["verdict"] = label
        return value
    return author


def test_a_plan_with_nothing_awaiting_the_doctor_reads_proceed_whatever_the_author_wrote():
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _author_says("caution")})
    assert outcome.artifact is not None
    assert not outcome.withheld_paths, outcome.withheld_paths
    assert outcome.artifact["plan"]["verdict"] == "proceed"


def test_a_plan_with_withheld_content_reads_caution_whatever_the_author_wrote():
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        if req.generation_stage == "verify_complete_artifact":
            for row in value["verdicts"]:
                if row["claim_path"] == "reassessment":
                    row.update(verdict="UNSUPPORTED", reason_codes=["X"], repairable=False)
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify,
                      "author_grounded_rehabilitation_plan": _author_says("proceed")})
    assert outcome.artifact is not None
    assert outcome.artifact["plan"]["verdict"] == "caution"
