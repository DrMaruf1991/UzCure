"""A retrieval outage is a recorded source GAP, never "no evidence exists".

The two-tier predicate read `pubmed_failed and (no second tier or it raised)`,
and the second tier (the guideline vector store) caught every exception and
returned `[]`. With that tier wired, a total NCBI outage returned an empty list,
indistinguishable from "no literature exists on this question"; the generation
proceeded on `evidence_retrieval_empty`, and the doctor was eventually told
"Required safety evidence is unavailable" -- a clinical-sounding verdict for a
network fault.

The distinction is still direct, and it lives in the retrieval audit, not in
the article list. Owner order 2026-10-09 (staging 05d9d0e9): one unreadable
source is one explicit, disclosed gap of THAT question - recorded as `failed`,
then as an `evidence_source_gap` row with reason `source_unavailable` that keeps
the question id - and never a stopped plan. PubMed answering with nothing is an
`empty` answer and no gap. These drive the real retriever, not a copy of its
decision.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.evidence_gaps import (
    SOURCE_GAP_AUDIT,
    SOURCE_UNAVAILABLE,
    evidence_gaps,
    gap_query_ids,
)
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever

QUERY = EvidenceQuery(condition="knee rehabilitation", query_id="q-knee")
ARTICLE = EvidenceArticle(
    pmid="90000001",
    title="t",
    journal="j",
    year="2024",
    url="https://pubmed.ncbi.nlm.nih.gov/90000001/",
    passage="p",
)


async def _down(*_):
    raise RuntimeError("NCBI unreachable")


async def _empty(*_):
    return []


async def _found(*_):
    return [ARTICLE]


def _retrieve(monkeypatch, pubmed, **kwargs):
    retriever = PubMedEvidenceRetriever(**kwargs)
    monkeypatch.setattr(retriever, "_search_pubmed", pubmed)
    return asyncio.run(retriever.retrieve(QUERY)), retriever.query_audit


def _summaries(audit):
    return [row["outcome"] for row in audit if row.get("kind") == "retrieval_summary"]


def _assert_recorded_as_source_gap(articles, audit):
    assert articles == []
    # Recorded as failed, never as an empty literature answer.
    assert _summaries(audit) == ["failed"]
    [gap_row] = [row for row in audit if row.get("kind") == SOURCE_GAP_AUDIT]
    assert (gap_row["query_id"], gap_row["source"], gap_row["reason"]) == ("q-knee", "pubmed", SOURCE_UNAVAILABLE)
    # The run's gap, keyed by the question: it is the question's disclosure,
    # so it is never also counted as "searched, no source passed screening".
    [gap] = evidence_gaps(audit)
    assert (gap["query_id"], gap["scope"], gap["clinician_verification_required"]) == ("q-knee", "question", True)
    assert gap_query_ids([gap]) == {"q-knee"}


def test_pubmed_down_is_a_recorded_source_gap_never_an_empty_answer(monkeypatch):
    _assert_recorded_as_source_gap(*_retrieve(monkeypatch, _down))


def test_pubmed_answering_nothing_is_a_literature_gap_not_an_outage(monkeypatch):
    articles, audit = _retrieve(monkeypatch, _empty)
    assert articles == []
    assert _summaries(audit) == ["empty"]
    assert not [row for row in audit if row.get("kind") == SOURCE_GAP_AUDIT]
    assert evidence_gaps(audit) == []


def test_pubmed_answering_is_served(monkeypatch):
    articles, audit = _retrieve(monkeypatch, _found)
    assert [a.pmid for a in articles] == [ARTICLE.pmid]
    assert _summaries(audit) == ["returned"] and evidence_gaps(audit) == []


@pytest.mark.parametrize("cache", [_empty, _down], ids=["cache_miss", "cache_unreadable"])
def test_a_cache_that_did_not_answer_cannot_turn_an_outage_into_a_gap(monkeypatch, cache):
    """An unreadable cache is a recorded miss (C5-3); it proves no absence, so the
    outage behind it is still the question's source gap, never an empty answer."""
    articles, audit = _retrieve(monkeypatch, _down, cache_lookup=cache)
    _assert_recorded_as_source_gap(articles, audit)
    [cache_row] = [row for row in audit if row.get("kind") == "cache_lookup"]
    assert cache_row["outcome"] == ("miss" if cache is _empty else "technical_failure")
