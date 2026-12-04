"""Every disclosure the pipeline writes reaches the doctor or is never written.

LEDGER C1-5. For a fact whose quotation could not be confirmed, the pipeline
appended "Could not be confirmed against the submitted text and was not
used: ..." to `outcome.disclosed_absences`, then REASSIGNED that list twice
(from the data-quality absences, then to [] before authoring, then from the
verified disclosure provenance): the line never reached any reader. The
doctor's actual notice is the item's finding (`fact_source_quote_invalid`,
folded with `unverifiable_facts_withheld`), which names the quotation as its
subject. The dead write claimed a disclosure that did
not exist and mislabelled an unconfirmed fact as an absence.

The reproduction tracks every value written to `disclosed_absences` through
the real pipeline and fails if any is discarded by a later reassignment; the
dead write is removed and the item's finding is the one disclosure,
delivered with its subject.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import candidate_pipeline
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

LOST: list[str] = []




class _TrackingOutcome(CandidateOutcome):
    def __setattr__(self, name, value):
        if name == "disclosed_absences":
            before = list(getattr(self, "disclosed_absences", []) or [])
            LOST.extend(line for line in before if "Could not be confirmed" in line and line not in value)
        super().__setattr__(name, value)


@pytest.fixture(autouse=True)
def tracked(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr(candidate_pipeline, "CandidateOutcome", _TrackingOutcome)
    LOST.clear()


def test_an_unconfirmed_fact_is_disclosed_once_and_the_disclosure_survives():
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"].append({**value["facts"][0], "value": "zeta observation", "source_quote": "A sentence nobody wrote."})
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess})
    assert outcome.artifact is not None
    assert LOST == [], "a disclosure was written and then discarded"
    delivered = to_generation_outcome(outcome, "en").plan.findings
    assert any(f.code in {"FACT_SOURCE_QUOTE_INVALID", "UNVERIFIABLE_FACTS_WITHHELD"} and f.subject for f in delivered)
