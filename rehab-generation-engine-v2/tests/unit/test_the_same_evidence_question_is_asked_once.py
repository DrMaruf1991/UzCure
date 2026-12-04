"""Two identical evidence questions asked at the same moment cost one search.

MEASURED ON THE DEPLOYED SYSTEM, not suspected. Staging job d51540bf (Uzbek
Cyrillic, build c2c7133, 2026-09-07) recorded 37 evidence audit rows:

    pubmed_search      23
    retrieval_summary  14

    DISTINCT pubmed queries: 9   ISSUED: 23
      x3  final=0   (total knee arthroplasty) AND ((gait training) AND (older ...
      x3  final=10  (total knee arthroplasty) AND ((rehabilitation) AND (older ...
      x3  final=10  (total knee arthroplasty) AND ((gait training)) AND ...
      x3  final=0   (total knee arthroplasty) AND ((resistance exercise) AND ...
      x3  final=0   (total knee arthroplasty) AND ((exercise) AND (patients ...
      x3  final=2   (total knee arthroplasty) AND ((stair training) AND ...
      x2  final=4   ...
      x2  final=2   ...
      x1  final=10  ...

    queries that returned NOTHING: 3 of 9, issued 9 times

FOURTEEN OF TWENTY-THREE SEARCHES WERE EXACT DUPLICATES. `retrieve` already
memoises on the query's own fields — and the memo is checked and filled with an
`await` in between, under `asyncio.gather` with
`CandidatePipeline._RETRIEVAL_CONCURRENCY = 3`. Three identical questions enter
the window together, all three find the memo empty, and all three search. The
repeat count in the ledger is 3, and the concurrency is 3; that is not a
coincidence, it is the bug's own signature.

The memo holds the WORK, not the result: the second caller awaits the first
caller's task instead of starting its own. Nothing clinical is decided here —
this is one question, asked once.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
)


class CountingRetriever(PubMedEvidenceRetriever):
    """The real memo and the real key, with the network replaced by a counter."""

    def __init__(self):  # noqa: D107 - deliberately skips the network wiring
        self._run_memo = {}
        self._query_audit = []
        self.searches = 0

    async def _retrieve_for(self, query: EvidenceQuery):
        self.searches += 1
        await asyncio.sleep(0.01)  # the window the racing callers share
        return []


def _query(intervention: str = "gait training") -> EvidenceQuery:
    return EvidenceQuery(
        condition="total knee arthroplasty",
        domain="exercise",
        query_id="q2",
        intervention=intervention,
        population="older adults using a walker after total knee arthroplasty",
        rehabilitation_phase="early postoperative rehabilitation",
    )


@pytest.mark.asyncio
async def test_three_identical_questions_asked_together_cost_one_search():
    """THE REPRODUCTION, at the pipeline's own concurrency of 3."""
    retriever = CountingRetriever()
    await asyncio.gather(*(retriever.retrieve(_query()) for _ in range(3)))
    assert retriever.searches == 1, (
        f"{retriever.searches} searches for one question; job d51540bf paid this 14 times"
    )


@pytest.mark.asyncio
async def test_the_same_question_under_three_labels_is_one_search():
    """THE SECOND ROOT, AND THE ONE THAT MADE THE FIRST FIX INVISIBLE.

    `domain` is a LABEL layer 1 attaches to its own question — "exercise",
    "safety", "progression". It never reaches the PubMed query string, and the
    articles are stamped with it per call AFTER the memo, precisely so that two
    domains may ask the same question. It was nevertheless part of the memo key,
    so the same clinical question asked under three labels was three paid
    searches and the memo could not hit at all.

    MEASURED, staging job 9294000b (English, build cb234ea, 2026-09-07):
    `retrieve() calls: 12, memo hits: 0`, 20 PubMed searches for 8 distinct
    query strings, five of them issued exactly three times.
    """
    retriever = CountingRetriever()
    from dataclasses import replace as _replace

    base = _query()
    await asyncio.gather(
        retriever.retrieve(_replace(base, domain="exercise")),
        retriever.retrieve(_replace(base, domain="safety")),
        retriever.retrieve(_replace(base, domain="progression")),
    )
    assert retriever.searches == 1, f"{retriever.searches} searches for one question under 3 labels"


@pytest.mark.asyncio
async def test_each_domain_still_stamps_its_own_articles():
    """The reason `domain` was in the key at all: an article must carry the
    domain of the question that asked for it, so the prompt cap is not
    domain-blind. That stamp happens per call, after the memo, and must survive
    the key change."""
    from dataclasses import replace as _replace
    from app.features.plan_generation.application.ports import EvidenceArticle

    class OneArticle(CountingRetriever):
        async def _retrieve_for(self, query):
            self.searches += 1
            return [EvidenceArticle(pmid="1", title="t", journal="j", year="2020", url="u")]

    retriever = OneArticle()
    base = _query()
    first = await retriever.retrieve(_replace(base, domain="exercise"))
    second = await retriever.retrieve(_replace(base, domain="safety"))
    assert retriever.searches == 1
    assert first[0].domain == "exercise"
    assert second[0].domain == "safety"


@pytest.mark.asyncio
async def test_different_questions_still_each_get_their_own_search():
    """The memo must not collapse questions that differ."""
    retriever = CountingRetriever()
    await asyncio.gather(
        retriever.retrieve(_query("gait training")),
        retriever.retrieve(_query("resistance exercise")),
        retriever.retrieve(_query("stair training")),
    )
    assert retriever.searches == 3


@pytest.mark.asyncio
async def test_a_later_repeat_still_hits_the_memo():
    """The sequential case that already worked must keep working."""
    retriever = CountingRetriever()
    await retriever.retrieve(_query())
    await retriever.retrieve(_query())
    assert retriever.searches == 1


@pytest.mark.asyncio
async def test_a_failed_search_is_not_memoised_as_an_answer():
    """A question that raised must be askable again, and the racers must all see
    the failure rather than one of them silently receiving an empty answer."""

    class Failing(CountingRetriever):
        async def _retrieve_for(self, query):
            self.searches += 1
            await asyncio.sleep(0.01)
            raise RuntimeError("pubmed unreachable")

    retriever = Failing()
    results = await asyncio.gather(
        *(retriever.retrieve(_query()) for _ in range(3)), return_exceptions=True
    )
    assert all(isinstance(item, RuntimeError) for item in results), results
    assert retriever.searches == 1
    # And the memo did not keep the failure as though it were an answer.
    retriever.__class__ = CountingRetriever
    await retriever.retrieve(_query())
    assert retriever.searches == 2
