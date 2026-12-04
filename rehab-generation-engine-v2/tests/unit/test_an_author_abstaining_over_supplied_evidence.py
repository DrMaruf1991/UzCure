"""OM-54 / L-10 / R1-02: the author abstains although the evidence pack is NOT empty.

The stop itself is right: an abstaining plan has no claim to verify, so the run
ends after two paid calls (assess, author) and, under NEVER-FAIL, the doctor
receives a draft. What the doctor was TOLD was wrong. An `evidence_unavailable`
verdict over a non-empty pack took the empty-pack cause,
GENERATION_DRAFT_EVIDENCE_UNAVAILABLE, whose sentence says "No published source
passed retrieval and relevance screening" - false when sources had passed and
were in the author's hands. Over a non-empty pack the verdict is the author's
own judgement of the supplied evidence: a clinical abstention whose reason is
the question the draft carries, in the author's words.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import doctor_draft
from app.features.plan_generation.application.review_localization import review_detail
from tests.bench import candidate_hooks
from tests.never_fail_support import assert_delivered_as_draft
from tests.unit.test_candidate_final_plan_contract import run

REASON = "The supplied sources do not support any programme for this case."


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _abstaining_author(verdict):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"].update(verdict=verdict, abstention_reason=REASON)
        return value

    return {**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author}


@pytest.mark.parametrize("verdict", ["evidence_unavailable", "insufficient_information", "contraindicated"])
def test_an_abstention_over_a_non_empty_pack_is_the_authors_clinical_question(verdict):
    outcome, provider = run(_abstaining_author(verdict))

    # The pack was not empty, and the run stopped after the two calls it needed.
    assert outcome.evidence_pack_size > 0
    assert outcome.logical_stages == ("assess_patient_context", "author_grounded_rehabilitation_plan")
    assert len(provider.calls) == 2

    # Never a failed job: a draft carrying the author's reason as the question.
    assert outcome.disposition == "HOLD" and outcome.failure == "author_abstained"
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.CLINICAL_QUESTION)
    first = outcome.artifact["draft_findings"][0]
    assert first["subject"] == REASON and first["subject_source"] == "plan"
    # The draft keeps the verdict the author gave.
    assert generated.plan.verdict.value == verdict

    # Nothing tells the doctor that no source passed screening.
    told = " ".join(str(f.get("detail") or "") for f in outcome.artifact["draft_findings"])
    told += " " + outcome.artifact["plan"]["abstention_reason"]
    assert review_detail(doctor_draft.EVIDENCE_UNAVAILABLE, "en") not in told
    assert "No published source passed" not in told
    assert outcome.technical_failure is None
