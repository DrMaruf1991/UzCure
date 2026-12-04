"""Concurrent retrievals do not steal each other's audit rows.

THE ROOT OF A FOUR-ROUND LOOP, and it is not in the retriever's memo at all.
`CheckpointEvidenceRetriever.retrieve` captured

    before = len(self._inner.query_audit)
    articles = await ...inner.retrieve(query)...
    entry = {"audit": list(self._inner.query_audit)[before:]}

around an `await`, while `CandidatePipeline._retrieve` dispatches these under
`asyncio.gather` with `_RETRIEVAL_CONCURRENCY = 3` and the inner retriever
appends every row to ONE cumulative list. Three coroutines each read `before`
as 0, then slice after all three have appended:

    A finishes -> slice [0:] = A            (A's rows recorded once)
    B finishes -> slice [0:] = A + B        (A's rows recorded again)
    C finishes -> slice [0:] = A + B + C    (A's rows a third time)

which is exactly the x3 / x2 / x1 distribution every live job showed:

    build cb234ea job 9294000b   20 search rows /  8 distinct
    build 6ccfdc7 job 678e7d78   28 search rows / 10 distinct
    build 7dc06fb job 2a7c16da   25 search rows / 10 distinct, and
        13 retrieval_summary rows carrying only 6 distinct (duration_ms, pmids)
        pairs — three identical to three decimal places at 1875.405 ms — while
        the run's own clock recorded evidence_retrieval = 4.528s against 24.38s
        of summed audit durations.

Identical sub-millisecond durations are one row counted repeatedly, not repeated
network calls. I read that inflated count as duplicate PubMed searches and made
three changes to the memo chasing it; none of them could move a number that was
never counting searches.

The slice is gone. Each call captures its own rows through a ContextVar, which
`asyncio` copies per task, so isolation is a property of the runtime rather than
of arithmetic on a shared list.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever,
)
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
)


class SlowInner(PubMedEvidenceRetriever):
    """The real audit recorder, with the network replaced by a beat."""

    def __init__(self, delay: float = 0.05):
        self._run_memo = {}
        self._query_audit = []
        self.delay = delay
        self.searches = 0

    async def _retrieve_for(self, query):
        self.searches += 1
        await asyncio.sleep(self.delay)
        self._record_query_audit(
            query, kind="pubmed_search", full_query_string=query.intervention
        )
        return [EvidenceArticle(pmid=query.intervention, title="t", journal="j", year="2020", url="u")]


class Memory:
    def __init__(self):
        self.rows = {}

    async def read(self, key):
        return self.rows.get(key)

    async def write(self, key, value):
        self.rows[key] = value


def _q(intervention: str) -> EvidenceQuery:
    return EvidenceQuery(condition="tka", intervention=intervention, query_id=intervention)


@pytest.mark.asyncio
async def test_three_concurrent_retrievals_record_three_rows_not_six():
    """THE REPRODUCTION, at the pipeline's own concurrency of 3."""
    inner, store = SlowInner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    await asyncio.gather(
        retriever.retrieve(_q("gait training")),
        retriever.retrieve(_q("balance training")),
        retriever.retrieve(_q("resistance exercise")),
    )
    assert inner.searches == 3
    rows = [r for r in retriever.query_audit if r["kind"] == "pubmed_search"]
    assert len(rows) == 3, f"{len(rows)} audit rows for 3 searches: {[r.get('full_query_string') for r in rows]}"
    assert sorted(r["full_query_string"] for r in rows) == [
        "balance training", "gait training", "resistance exercise",
    ]


@pytest.mark.asyncio
async def test_each_checkpoint_entry_holds_only_its_own_rows():
    """The stored entry is replayed on a later attempt, so a stolen row would
    be persisted and replayed for ever."""
    inner, store = SlowInner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    await asyncio.gather(
        retriever.retrieve(_q("gait training")), retriever.retrieve(_q("balance training"))
    )
    for entry in store.rows.values():
        searches = [r for r in entry["audit"] if r["kind"] == "pubmed_search"]
        assert len(searches) == 1, entry["audit"]


@pytest.mark.asyncio
async def test_a_sequential_pair_is_still_one_row_each():
    inner, store = SlowInner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    await retriever.retrieve(_q("gait training"))
    await retriever.retrieve(_q("balance training"))
    rows = [r for r in retriever.query_audit if r["kind"] == "pubmed_search"]
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_the_audit_still_travels_when_the_search_fails():
    """A failed search is evidence about the retrieval operation and must stay
    on the current run's record."""

    class Failing(SlowInner):
        async def _retrieve_for(self, query):
            self._record_query_audit(query, kind="pubmed_search", full_query_string="x")
            raise RuntimeError("unreachable")

    retriever = CheckpointEvidenceRetriever(Failing(), Memory())
    with pytest.raises(RuntimeError):
        await retriever.retrieve(_q("gait training"))
    assert [r["kind"] for r in retriever.query_audit].count("pubmed_search") == 1
