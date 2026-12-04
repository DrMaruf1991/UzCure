"""Twelve planned evidence questions, four distinct: four searches.

THREE ATTEMPTS AT THE MEMO, THREE MEASUREMENTS SAYING IT DID NOT WORK. The
retriever memoises on the query's own fields; sharing the in-flight task fixed a
real race and changed nothing live, and removing the `domain` label from the key
fixed a real defect and changed nothing live either:

    build cb234ea, job 9294000b   retrieve() calls 12, memo hits 0, 20 searches /  8 distinct
    build 6ccfdc7, job 678e7d78   retrieve() calls 12, memo hits 0, 28 searches / 10 distinct

Zero memo hits across twelve calls, twice, with the same query strings repeated
three times each. The memo is per retriever INSTANCE and nothing about the key
can survive a fresh instance, so this stops trying to fix the memo and fixes the
thing the memo was compensating for.

LAYER 1 PLANS TWELVE QUESTIONS AND ASKS FOUR. The duplicates are in the plan
itself — the model writes the same clinical question several times under
different labels — and the pipeline dispatches the list verbatim. Grouping the
PLAN before dispatch is one place, owned by the pipeline, that no instance
lifetime can defeat. Every planned query still gets its own answer and its own
domain stamp; the network is asked once per distinct question.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    retrieval_group_key,
)
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery


class CountingEvidence:
    def __init__(self):
        self.asked: list[EvidenceQuery] = []

    async def retrieve(self, query: EvidenceQuery):
        self.asked.append(query)
        await asyncio.sleep(0)
        return [
            EvidenceArticle(
                pmid=f"pmid-{query.intervention}", title="t", journal="j", year="2020",
                url="u", domain=query.domain,
                query_ids=(query.query_id,) if query.query_id else (),
            )
        ]


def _q(query_id: str, intervention: str, domain: str = "exercise", **over) -> dict:
    return {
        "query_id": query_id, "condition": "total knee arthroplasty", "domain": domain,
        "intervention": intervention, "population": "adults after total knee arthroplasty",
        "rehabilitation_phase": "early postoperative rehabilitation", "status": "REQUIRED",
        **over,
    }


def _pipeline(evidence):
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    pipe._evidence = evidence
    return pipe


def _run(pipe, planned):
    return asyncio.run(pipe._retrieve(planned))


def test_the_same_question_under_three_labels_is_one_search():
    """THE REPRODUCTION, in the shape the ledger recorded: one clinical question
    planned three times under three domain labels."""
    evidence = CountingEvidence()
    planned = [
        _q("q1", "gait training", "exercise"),
        _q("q2", "gait training", "safety"),
        _q("q3", "gait training", "progression"),
    ]
    pack = _run(_pipeline(evidence), planned)
    assert len(evidence.asked) == 1, f"{len(evidence.asked)} searches for one question"
    assert len(pack) == 1
    # Every planner's id is still attached, so nothing downstream loses its answer.
    assert set(pack[0].query_ids) == {"q1", "q2", "q3"}


def test_every_planner_id_that_asked_survives_on_the_answer():
    """WHAT THE PACK CAN ACTUALLY CARRY, checked rather than assumed.

    `EvidenceArticle.domain` is single-valued and the pack has always
    deduplicated by pmid, keeping the FIRST article and merging only its
    `query_ids`. So two domains that asked questions returning the same paper
    already collapsed to one domain before this change — grouping the plan
    loses nothing that the merge was not already discarding. What must survive,
    and does, is every planner id that asked."""
    evidence = CountingEvidence()
    planned = [_q("q1", "gait training", "exercise"), _q("q2", "gait training", "safety")]
    pack = _run(_pipeline(evidence), planned)
    assert len(evidence.asked) == 1
    assert len(pack) == 1
    assert set(pack[0].query_ids) == {"q1", "q2"}
    # Since ledger C2-4 the merge also keeps every asking domain's label.
    assert set(pack[0].domain.split("; ")) == {"exercise", "safety"}


def test_two_domains_asking_different_questions_keep_their_own_stamps():
    """The case the domain stamp exists for is untouched: different questions,
    different papers, each stamped by the domain that asked."""
    evidence = CountingEvidence()
    planned = [_q("q1", "gait training", "exercise"), _q("q2", "balance training", "safety")]
    pack = _run(_pipeline(evidence), planned)
    assert len(evidence.asked) == 2
    assert {a.domain for a in pack} == {"exercise", "safety"}


def test_distinct_questions_are_all_still_asked():
    evidence = CountingEvidence()
    planned = [
        _q("q1", "gait training"), _q("q2", "resistance exercise"),
        _q("q3", "balance training"), _q("q4", "range of motion exercise"),
    ]
    _run(_pipeline(evidence), planned)
    assert len(evidence.asked) == 4


def test_a_different_population_or_phase_is_a_different_question():
    evidence = CountingEvidence()
    planned = [
        _q("q1", "gait training", population="older adults"),
        _q("q2", "gait training", population="adults with diabetes"),
        _q("q3", "gait training", rehabilitation_phase="late rehabilitation"),
    ]
    _run(_pipeline(evidence), planned)
    assert len(evidence.asked) == 3


def test_the_group_key_ignores_only_what_does_not_reach_the_search():
    """`query_id`, `domain`, `status` and `reason` are the planner's bookkeeping;
    they never enter the query string, so they must never split a group."""
    a = retrieval_group_key(_q("q1", "gait training", "exercise", status="REQUIRED", reason="a"))
    b = retrieval_group_key(_q("q9", "gait training", "safety", status="OPTIONAL", reason="b"))
    assert a == b
    assert retrieval_group_key(_q("q1", "gait training")) != retrieval_group_key(
        _q("q1", "balance training")
    )


def test_the_pack_keeps_the_order_the_questions_were_planned_in():
    evidence = CountingEvidence()
    planned = [_q("q1", "gait training"), _q("q2", "balance training"), _q("q3", "gait training")]
    pack = _run(_pipeline(evidence), planned)
    assert [a.pmid for a in pack] == ["pmid-gait training", "pmid-balance training"]
