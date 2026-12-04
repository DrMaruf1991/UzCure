"""PubMed evidence must carry the passage used to support clinical claims.

Live job 72b9dcea... retrieved nine exercise articles, but its network trace
contained only ``esearch`` and ``esummary`` calls.  ESummary has bibliographic
metadata, not abstracts.  ``EvidenceArticle.passage`` therefore received ``""``
for every source and the independent verifier correctly rejected every detailed
phase/safety claim.  These tests pin the missing EFetch boundary itself.
"""

from __future__ import annotations

import pytest

from app.services.rehab.pubmed_service import PubMedService
from app.features.plan_generation.infrastructure.evidence_retriever import (
    _cache_results_to_articles,
)


class _Response:
    status_code = 200

    def __init__(self, *, payload=None, text=""):
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class _Client:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_search_fetches_and_preserves_abstract_passages(monkeypatch):
    import httpx
    import app.services.rehab.pubmed_service as module

    calls: list[str] = []

    async def _fake_get(_client, url, *, params):
        calls.append(url)
        if url.endswith("/esearch.fcgi"):
            return _Response(payload={"esearchresult": {"idlist": ["123"]}})
        if url.endswith("/esummary.fcgi"):
            return _Response(
                payload={
                    "result": {
                        "123": {
                            "uid": "123",
                            "title": "Rehabilitation after knee arthroplasty",
                            "authors": [],
                            "source": "Journal",
                            "pubdate": "2025",
                            "pubtype": ["Randomized Controlled Trial"],
                        }
                    }
                }
            )
        if url.endswith("/efetch.fcgi"):
            return _Response(
                text=(
                    "<PubmedArticleSet><PubmedArticle><MedlineCitation PMID='123'>"
                    "<Article><Abstract>"
                    "<AbstractText Label='OBJECTIVE'>Evaluate progressive rehabilitation.</AbstractText>"
                    "<AbstractText Label='RESULTS'>Function improved without excess adverse events.</AbstractText>"
                    "</Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
                )
            )
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    monkeypatch.setattr(module, "_aget_with_retry", _fake_get)
    monkeypatch.setattr(module, "_ncbi_params", lambda **values: values)

    articles, _audit = await PubMedService().search(
        condition="knee arthroplasty",
        allow_widening=False,
        apply_decay=False,
        apply_retraction_filter=False,
        apply_suppression=False,
    )

    assert any(url.endswith("/efetch.fcgi") for url in calls)
    assert len(articles) == 1
    assert articles[0].abstract == (
        "OBJECTIVE: Evaluate progressive rehabilitation. "
        "RESULTS: Function improved without excess adverse events."
    )
    assert articles[0].to_dict()["abstract"] == articles[0].abstract


def test_cached_pubmed_metadata_without_a_passage_cannot_ground_a_claim():
    row = {
        "pmid": "123",
        "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
        "title": "A title is not an evidence passage",
        "year": "2025",
        "decay_status": "current",
    }

    assert _cache_results_to_articles([row]) == []
