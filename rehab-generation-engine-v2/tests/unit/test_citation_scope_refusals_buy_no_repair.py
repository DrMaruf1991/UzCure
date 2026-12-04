"""A citation-scope objection under a plan item buys no repair, and the verify
prompt says so.

LEDGER A01-1 / OM-84 and deep-3 C-5. The verify prompt asks for UNSUPPORTED +
PROVENANCE_INCOMPLETE when an author sentence cites a fact that does not entail
all of it, and promised "a bookkeeping repair the bounded repair performs". For
a sentence beneath a plan item the server never buys that repair: the sentence
is folded and the item stands on its own claim (citation scope is not content,
staging f03ecbe8). The same objection returned as POLICY_VIOLATION +
PROVENANCE_INCOMPLETE (staging becc150f shape) was tested on UNSUPPORTED only:
it was promoted to the item, re-classed repairable and bought a repair + recheck
of the item for citation bookkeeping.

Driven through the real pipeline on the recorded staging job f03ecbe8 (the
protected corpus; skipped without it). The recorded provider raises on any
call the live run did not buy, so a repair bought here is visible as an
exhausted record.
"""

from __future__ import annotations

import copy

import pytest

from app.features.plan_generation.application.llm_functions import VERIFY_COMPLETE_ARTIFACT_PROMPT
from tests.replay.staging_corpus import load_corpus, replay

_JOBS = {job.short: job for job in load_corpus()}
_CORPUS = pytest.mark.skipif("f03ecbe8" not in _JOBS, reason="protected staging replay corpus not supplied")

_ITEM = "diet_plan.additional_recommendations.0"


def _with_verdict(verdict: str):
    job = copy.deepcopy(_JOBS["f03ecbe8"])
    for call in job.calls:
        if call["stage"] == "verify_complete_artifact":
            for row in call["response_json"]["verdicts"]:
                if row["claim_path"] == _ITEM:
                    row["verdict"] = verdict
                    assert row["reason_codes"] == ["PROVENANCE_INCOMPLETE"]
    return job


@_CORPUS
@pytest.mark.parametrize("verdict", ["UNSUPPORTED", "POLICY_VIOLATION"])
def test_a_citation_scope_objection_beneath_an_item_buys_no_repair(verdict):
    result = replay(_with_verdict(verdict))
    assert result.error is None, result.error
    assert "repair_rejected_artifact_paths" not in result.stages, (
        f"{verdict} + PROVENANCE_INCOMPLETE bought a repair: {result.stages} {result.exhausted}"
    )
    outcome = result.outcome
    assert outcome.artifact is not None
    gate = next(g for g in outcome.gates if g.get("gate") == "repair")
    assert _ITEM in gate["folded_sentences"]
    promoted = [g for g in outcome.gates if g.get("decision") == "promoted"]
    scope = [r for g in promoted for r in g["promoted_descendant_refusals"] if r["refused_path"] == _ITEM]
    assert scope and scope[0].get("scope") == "citation_only_not_promoted"
    assert scope[0]["verdict"] == verdict


def test_the_verify_prompt_promises_the_citation_repair_only_where_it_is_bought():
    paragraph = VERIFY_COMPLETE_ARTIFACT_PROMPT.split("PROVENANCE COMPLETION", 1)[1].split("SAFETY LEAVES", 1)[0]
    assert "That is a bookkeeping\nrepair the bounded repair performs" not in paragraph
    assert "`statements.N`" in paragraph
    # LM-16 (1adf018): no repair is ever bought; the item-level statement is withheld.
    assert "beneath a plan item is\nwithheld for citation scope" in paragraph
    assert "bounded repair" not in paragraph
