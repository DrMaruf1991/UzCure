"""A checkpoint replay is not a PubMed search, and the audit must not say it is.

THIS INSTRUMENT SENT ME AFTER A DEFECT THAT DOES NOT EXIST, FOUR TIMES. Reading
`evidence_query_audit` on live jobs, I measured "23 PubMed searches for 9
distinct queries", then 20/8, then 28/10, then 25/10, and made three changes to
the retriever's memo chasing duplicate network calls. The audit was
double-counting.

PROOF, staging job 2a7c16da (English, build 7dc06fb, 2026-09-07):

    retrieval_summary rows: 13
    distinct (duration_ms, pmids) pairs: 6
      x3 IDENTICAL duration+pmids -> 1875.405ms | 33715964,27813347,32459670,...
      x3 IDENTICAL duration+pmids -> 1574.823ms | 39126462,27509603
      x2 ... x2 ... x2 ...

    segment evidence_retrieval = 4.528s
    sum of summary durations   = 24.38s

Three rows carrying the same duration to three decimal places are not three
network calls, and the run's own clock says retrieval took 4.5 seconds while the
audit claims 24.4 seconds of searching. THE CLOCK IS THE TRUTH: there were about
six retrievals, and evidence was 1.3% of a 353-second generation — never the
bottleneck the audit made it look like.

THE ROOT is `CheckpointEvidenceRetriever.retrieve`
(app/features/plan_generation/infrastructure/candidate_checkpoint.py:206). On a
checkpoint HIT it does no search and still does
`self.query_audit.extend(entry["audit"])`, re-emitting the rows the first search
recorded. A duplicate question is answered from the checkpoint — correctly, for
free — and reported as though it had been asked again.

A replayed row is now stamped, so a reader can count searches and replays apart.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever,
)
from app.features.plan_generation.infrastructure.evidence_retriever import record_call_audit


class Inner:
    """A retriever that records one audit row per real search, as the live one does."""

    def __init__(self):
        self.searches = 0
        self.query_audit: list[dict] = []

    def _record(self, row):
        """The way production records: the retriever's own list AND the
        retrieval currently being captured."""
        self.query_audit.append(row)
        record_call_audit(row)

    async def retrieve(self, query):
        self.searches += 1
        self._record(
            {"kind": "pubmed_search", "duration_ms": 1875.405, "query": {"query_id": query.query_id}}
        )
        self._record({"kind": "retrieval_summary", "duration_ms": 1875.405, "pmids": ["1"]})
        return [EvidenceArticle(pmid="1", title="t", journal="j", year="2020", url="u")]


class Memory:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    async def read(self, key):
        return self.rows.get(key)

    async def write(self, key, value):
        self.rows[key] = value


def _query():
    return EvidenceQuery(condition="total knee arthroplasty", intervention="gait training")


def test_the_same_question_twice_is_one_search_and_one_replay():
    """THE REPRODUCTION: the second ask costs no network and must not be
    counted as though it did."""
    inner, store = Inner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    asyncio.run(retriever.retrieve(_query()))
    asyncio.run(retriever.retrieve(_query()))
    assert inner.searches == 1, "the checkpoint already prevents the second search"
    searched = [r for r in retriever.query_audit if not r.get("checkpoint_replay")]
    replayed = [r for r in retriever.query_audit if r.get("checkpoint_replay")]
    assert len(searched) == 2, "one search records its own two rows"
    assert len(replayed) == 2, "the replay is on the record, marked as a replay"


def test_a_reader_can_count_the_searches_that_actually_happened():
    """What every probe against a live job needs to be able to do, and could
    not: separate the network from the checkpoint."""
    inner, store = Inner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    for _ in range(3):
        asyncio.run(retriever.retrieve(_query()))
    real = [
        r for r in retriever.query_audit
        if r["kind"] == "pubmed_search" and not r.get("checkpoint_replay")
    ]
    assert len(real) == inner.searches == 1


def test_the_replayed_row_keeps_everything_else_it_said():
    inner, store = Inner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    asyncio.run(retriever.retrieve(_query()))
    asyncio.run(retriever.retrieve(_query()))
    replay = next(r for r in retriever.query_audit if r.get("checkpoint_replay"))
    assert replay["duration_ms"] == 1875.405
    assert replay["kind"] in {"pubmed_search", "retrieval_summary"}


def test_a_first_ask_is_never_marked_as_a_replay():
    inner, store = Inner(), Memory()
    retriever = CheckpointEvidenceRetriever(inner, store)
    asyncio.run(retriever.retrieve(_query()))
    assert all(not r.get("checkpoint_replay") for r in retriever.query_audit)
