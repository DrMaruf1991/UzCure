"""Independent exact-cache boundaries, entirely synthetic and local."""

import asyncio
from dataclasses import replace
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.models.evidence_cache import EvidenceCache
from app.services.exact_pubmed_cache import request_identity, read_exact, write_exact
from app.services.rehab.pubmed_service import ArticleResult, SearchAuditRecord
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from app.features.plan_generation.application.ports import EvidenceQuery


def response():
    return [
        ArticleResult(
            "123",
            "Synthetic balance training",
            ["Synthetic author"],
            "Fixture",
            "2026",
            "https://example.invalid/paper",
            abstract="Synthetic balance training fixture",
            publication_types=["Randomized Controlled Trial"],
        )
    ], SearchAuditRecord(
        "synthetic", "balance", "synthetic-query", source="pubmed_live", pmids_final=["123"]
    )


def test_nested_cache_values_are_independent():
    engine = create_engine("sqlite:///:memory:")
    EvidenceCache.__table__.create(engine)
    with Session(engine) as db:
        identity = request_identity("synthetic", "balance", {})
        write_exact(db, identity, *response())
        held_row = db.query(EvidenceCache).one()
        first = read_exact(db, identity)
        first[0][0].authors.append("Changed by reader")
        first[0][0].publication_types.clear()
        first[1].pmids_final.append("999")
        second = read_exact(db, identity)
        assert second[0][0].authors == ["Synthetic author"]
        assert second[0][0].publication_types == ["Randomized Controlled Trial"]
        assert second[1].pmids_final == ["123"]
        assert held_row.results_json[0]["authors"] == ["Synthetic author"]


@pytest.mark.asyncio
async def test_cache_write_cancellation_does_not_relabel_completed_dispatch():
    storing = asyncio.Event()

    class Service:
        db = None

        async def search(self, *args, **kwargs):
            return response()

    async def store(*args):
        storing.set()
        await asyncio.Event().wait()

    retriever = PubMedEvidenceRetriever(exact_cache_store=store)
    reader = asyncio.create_task(retriever._shared_pubmed_search(Service(), "synthetic", "balance"))
    await asyncio.wait_for(storing.wait(), timeout=2)
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader
    await asyncio.sleep(0)
    rows = [r for r in retriever.query_audit if r["kind"] == "pubmed_dispatch"]
    assert len(rows) == 1 and rows[0]["outcome"] == "completed", rows


@pytest.mark.asyncio
async def test_cache_lookup_cancellation_never_starts_physical_dispatch():
    looking = asyncio.Event()

    class Service:
        db = None
        calls = 0

        async def search(self, *args, **kwargs):
            self.calls += 1
            return response()

    async def lookup(*args):
        looking.set()
        await asyncio.Event().wait()

    service = Service()
    retriever = PubMedEvidenceRetriever(exact_cache_lookup=lookup)
    reader = asyncio.create_task(retriever._shared_pubmed_search(service, "synthetic", "balance"))
    await asyncio.wait_for(looking.wait(), timeout=2)
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader
    await asyncio.sleep(0)
    assert service.calls == 0
    assert not [r for r in retriever.query_audit if r["kind"] == "pubmed_dispatch"]


@pytest.mark.asyncio
async def test_cached_candidate_still_screened_for_each_current_question(monkeypatch):
    questions = []

    async def lookup(*args):
        articles, audit = response()
        audit.source = "pubmed_exact_cache"
        return articles, audit

    def screen(article, query):
        questions.append(query.query_id)
        return query.query_id == "first-question"

    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.evidence_retriever.evidence_matches_query",
        screen,
    )
    first = EvidenceQuery(
        condition="synthetic", intervention="balance", query_id="first-question", status="REQUIRED"
    )
    first_reader = PubMedEvidenceRetriever(exact_cache_lookup=lookup)
    second_reader = PubMedEvidenceRetriever(exact_cache_lookup=lookup)
    first_result = await first_reader.retrieve(first)
    second_result = await second_reader.retrieve(replace(first, query_id="second-question"))
    assert len(first_result) == 1 and first_result[0].query_ids == ("first-question",)
    assert second_result == []
    assert "first-question" in questions and "second-question" in questions
    assert not [
        row
        for reader in [first_reader, second_reader]
        for row in reader.query_audit
        if row["kind"] == "pubmed_dispatch"
    ]
