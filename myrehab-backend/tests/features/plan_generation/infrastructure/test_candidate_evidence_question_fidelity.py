"""Keep the question the assessor actually asked, including an honest miss.

Regression input is all eight questions from frozen run 0bcee740 (2026-09-06).
The service is mocked: no provider, PubMed or database calls are made.
"""

import json
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    EvidenceUnavailable,
    PubMedEvidenceRetriever,
    _DOMAIN_INTERVENTION,
    _intervention_for,
    evidence_matches_query,
)
from app.services.rehab.pubmed_service import PubMedService, SearchAuditRecord


QUESTIONS = json.loads(
    (Path(__file__).resolve().parents[3] / "fixtures/candidate_retrieval_questions.json")
    .read_text(encoding="utf-8")
)


def question(data):
    return EvidenceQuery(**{**data, "drugs": tuple(data["drugs"]), "origin_ids": tuple(data["origin_ids"])})


def source(pmid="12345678", title="Stroke rehabilitation", passage="Swallowing safety after chronic stroke"):
    return EvidenceArticle(pmid=pmid, title=title, journal="Fixture", year="2025",
                           url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", passage=passage)


@pytest.mark.asyncio
@pytest.mark.parametrize("data", QUESTIONS, ids=lambda q: q["query_id"])
async def test_all_eight_actual_domains_preserve_the_explicit_question(monkeypatch, data):
    query = question(data)
    assert query.domain not in _DOMAIN_INTERVENTION
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention, kwargs))
        return [], SearchAuditRecord(condition, intervention, f"({condition}) AND ({intervention})",
                                     source="pubmed_live_empty", search_duration_ms=12.5)

    monkeypatch.setattr(PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever()
    assert await retriever.retrieve(query) == []
    # No sentence-AND dead request. All original clinical qualifiers remain
    # in the audit and applicability question; the index gets topic + drugs.
    assert len(seen) == 1
    for later_condition, later_intervention, _ in seen[1:]:
        assert later_condition == query.condition
        assert query.intervention in later_intervention
        assert all(drug in later_intervention for drug in query.drugs)
    condition, intervention, options = seen[0]
    assert condition == query.condition
    assert query.intervention in intervention
    assert query.population not in intervention
    assert query.rehabilitation_phase not in intervention
    assert all(drug in intervention for drug in query.drugs)
    assert options["allow_widening"] is False
    assert options["restrict_to_rehab"] is False
    audit = retriever.query_audit
    assert audit[-1]["outcome"] == "empty"
    assert audit[-1]["query"]["query_id"] == query.query_id
    for field in ("condition", "intervention", "population", "rehabilitation_phase", "drugs", "origin_ids"):
        assert audit[-1]["query"][field] == asdict(query)[field]
    # Rows are found by kind, not position: since 69f0426a a pubmed_dispatch
    # ledger row precedes each search. Every search keeps its own audit.
    searches = [row for row in audit if row.get("kind") == "pubmed_search"]
    assert len(searches) == len(seen)
    assert all(row["audit"]["full_query_string"] for row in searches)
    assert searches[0]["audit"]["search_duration_ms"] == 12.5
    assert audit[-1]["estimated_cost_usd"] is None


@pytest.mark.asyncio
async def test_swallowing_miss_does_not_trigger_generic_stroke_search(monkeypatch):
    query = question(QUESTIONS[-1])
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append(condition)
        # The previous relaxation returned ten stroke articles at this branch.
        if "swallowing" not in condition:
            return [SimpleNamespace(pmid="30571419", title="Dual-task walking reduces falls after stroke",
                                    url="https://pubmed.ncbi.nlm.nih.gov/30571419/",
                                    abstract="Balance and walking after chronic stroke.")], None
        return [], SearchAuditRecord(condition, intervention, "query", source="pubmed_live_empty")

    monkeypatch.setattr(PubMedService, "search", search)
    assert await PubMedEvidenceRetriever().retrieve(query) == []
    assert set(seen) == {query.condition}


def test_swallowing_question_requires_swallowing_topic_not_shared_stroke_word():
    query = question(QUESTIONS[-1])
    broad = source(title="Mindfulness exercise after chronic stroke",
                   passage="Chronic stroke exercise safety improves emotional adaptation and communication.")
    targeted = source(title="Swallowing after chronic stroke", passage="Swallowing safety assessment.")
    assert not evidence_matches_query(broad, query)
    assert evidence_matches_query(targeted, query)


@pytest.mark.asyncio
async def test_cache_and_vector_fallback_obey_same_question_topic(monkeypatch):
    query = question(QUESTIONS[-1])
    broad = source(passage="Exercise safety and communication after stroke.")
    vectors = []

    async def cache(*_):
        return [broad]

    async def search(*_, **__):
        return [], SearchAuditRecord("stroke", "swallowing", "query", source="pubmed_live_empty")

    async def fallback(text):
        vectors.append(text)
        return [{"pmid": broad.pmid, "url": broad.url, "title": broad.title, "content": broad.passage}]

    monkeypatch.setattr(PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever(cache_lookup=cache, guideline_fallback=fallback)
    assert await retriever.retrieve(query) == []
    assert query.condition in vectors[0] and query.intervention in vectors[0]
    assert query.population in vectors[0] and query.rehabilitation_phase in vectors[0]


@pytest.mark.asyncio
async def test_query_ids_survive_memo_without_cross_contaminating_cached_results(monkeypatch):
    retriever = PubMedEvidenceRetriever()
    calls = []

    async def retrieve(query):
        calls.append(query)
        return [source()]

    monkeypatch.setattr(retriever, "_retrieve_for", retrieve)
    q1 = question(QUESTIONS[-1])
    q2 = replace(q1, query_id="ANOTHER_NEED", origin_ids=("another_source",))
    first = await retriever.retrieve(q1)
    second = await retriever.retrieve(q2)
    assert len(calls) == 1
    assert first[0].query_ids == (q1.query_id,)
    assert second[0].query_ids == (q2.query_id,)
    assert retriever.query_audit[-1]["memo_hit"] is True
    audit = retriever.query_audit
    audit[-1]["query"]["query_id"] = "tampered"
    assert retriever.query_audit[-1]["query"]["query_id"] == "ANOTHER_NEED"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    {"drugs": ("baclofen",)}, {"intervention": "Different intervention"},
    {"population": "Different population"}, {"rehabilitation_phase": "Different phase"},
])
async def test_memo_does_not_reuse_a_different_question(monkeypatch, change):
    retriever = PubMedEvidenceRetriever()
    calls = []

    async def retrieve(query):
        calls.append(query)
        return []

    monkeypatch.setattr(retriever, "_retrieve_for", retrieve)
    q = question(QUESTIONS[-1])
    await retriever.retrieve(q)
    await retriever.retrieve(replace(q, **change))
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_failed_source_retains_query_id_and_does_not_become_literature_gap(monkeypatch):
    async def search(*_, **__):
        return [], SearchAuditRecord("stroke", "swallowing", "query", source="pubmed_error")

    monkeypatch.setattr(PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever()
    with pytest.raises(EvidenceUnavailable):
        await retriever.retrieve(question(QUESTIONS[-1]))
    assert retriever.query_audit[-1]["outcome"] == "failed"
    assert retriever.query_audit[-1]["query"]["query_id"] == "Q8"


def test_unknown_legacy_domain_cannot_substitute_rehabilitation():
    with pytest.raises(ValueError, match="explicit intervention"):
        _intervention_for(EvidenceQuery(condition="stroke", domain="unrecognised"))


def test_structured_query_requires_explicit_intervention():
    with pytest.raises(ValueError, match="explicit intervention"):
        _intervention_for(EvidenceQuery(condition="stroke", query_id="Q8", domain="exercise"))
