"""NLM publication metadata must survive retrieval and cache boundaries."""
import asyncio
import pytest

from app.services.rehab.pubmed_service import ArticleResult, filter_retracted
from app.features.plan_generation.infrastructure.evidence_retriever import _cache_results_to_articles
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery


@pytest.mark.parametrize("publication_type", ["Retracted Publication", "Retraction Notice", "Retraction of Publication"])
def test_known_retraction_metadata_is_enforced_without_a_database(publication_type):
    row = ArticleResult(pmid="123", title="Synthetic", authors=[], journal="Test", year="2026",
        url="https://example.invalid/123", abstract="Synthetic passage", publication_types=[publication_type])
    kept, rejected = filter_retracted(None, [row])
    assert kept == []
    assert rejected == ["123"]


def test_cached_retracted_source_cannot_reenter_the_pack():
    rows = [{"pmid": "123", "title": "Synthetic", "url": "https://example.invalid/123",
             "abstract": "Synthetic passage", "publication_types": ["Retracted Publication"]}]
    assert _cache_results_to_articles(rows) == []


def test_an_ordinary_publication_is_not_removed_by_an_unrelated_retraction_word_in_title():
    row = ArticleResult(pmid="123", title="A review of retraction metadata", authors=[], journal="Test", year="2026",
        url="https://example.invalid/123", abstract="Synthetic passage", publication_types=["Journal Article"])
    assert filter_retracted(None, [row]) == ([row], [])


def test_local_retraction_is_rechecked_even_after_a_memo_hit():
    rejected = set()
    async def lookup(pmids):
        assert pmids == ["123"]
        return set(rejected)
    class Retriever(PubMedEvidenceRetriever):
        async def _retrieve_for(self, query):
            return [EvidenceArticle("123", "Synthetic", "Test", "2026", "https://example.invalid/123", passage="Synthetic")]
    async def exercise():
        retriever = Retriever(retraction_lookup=lookup)
        query = EvidenceQuery(condition="synthetic")
        assert len(await retriever.retrieve(query)) == 1
        rejected.add("123")
        assert await retriever.retrieve(query) == []
        assert retriever.query_audit[-2]["pmids_excluded"] == ["123"]
    asyncio.run(exercise())


def test_failed_retraction_check_is_disclosed_without_fabricated_clearance():
    async def unavailable(pmids):
        raise ConnectionError("synthetic failure")
    class Retriever(PubMedEvidenceRetriever):
        async def _retrieve_for(self, query):
            return [EvidenceArticle("123", "Synthetic", "Test", "2026", "https://example.invalid/123", passage="Synthetic")]
    retriever = Retriever(retraction_lookup=unavailable)
    result = asyncio.run(retriever.retrieve(EvidenceQuery(condition="synthetic")))
    assert result[0].retraction_status == "check_unavailable"
    assert retriever.query_audit[-2]["checked_local_log"] is False
