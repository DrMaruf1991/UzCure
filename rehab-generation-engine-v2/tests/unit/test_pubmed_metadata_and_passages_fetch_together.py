"""ESummary and EFetch depend only on the PMID list; they run together (A3 D8, OM-58N).

They ran one after the other, so every search paid both round trips (plus their
retries) in series inside the shared evidence window. They also opened a new
HTTP client per search, one TLS handshake per question form; the client is now
shared per event loop, so the forms of a question and the questions of a job
reuse one connection pool.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

import app.services.rehab.ncbi_rate_limiter as ncbi_rate_limiter
import app.services.rehab.pubmed_service as service


class _Limiter:
    async def acquire_async(self, max_wait=None):
        return None

    async def defer_async(self, seconds):
        return None


def _payloads(request: httpx.Request):
    name = request.url.path.rsplit("/", 1)[-1]
    if name == "esearch.fcgi":
        return httpx.Response(200, json={"esearchresult": {"idlist": ["123"]}})
    if name == "esummary.fcgi":
        return httpx.Response(200, json={"result": {"123": {
            "uid": "123", "title": "T", "authors": [], "source": "J", "pubdate": "2024",
            "pubtype": ["Randomized Controlled Trial"]}}})
    return httpx.Response(200, text=(
        "<PubmedArticleSet><PubmedArticle><MedlineCitation PMID='123'><Article><Abstract>"
        "<AbstractText>Passage.</AbstractText></Abstract></Article></MedlineCitation>"
        "</PubmedArticle></PubmedArticleSet>"))


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_esummary_and_efetch_are_in_flight_together(monkeypatch):
    in_flight: set[str] = set()
    overlap: list[set[str]] = []
    both_started = asyncio.Event()

    async def handle(request: httpx.Request):
        name = request.url.path.rsplit("/", 1)[-1]
        in_flight.add(name)
        if {"esummary.fcgi", "efetch.fcgi"} <= in_flight:
            both_started.set()
        if name != "esearch.fcgi":
            try:
                await asyncio.wait_for(both_started.wait(), 1.0)
            except TimeoutError:
                pass
            overlap.append(set(in_flight))
        in_flight.discard(name)
        return _payloads(request)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(ncbi_rate_limiter, "get_ncbi_rate_limiter", lambda: _Limiter())
    articles, audit = await service.PubMedService().search(
        "knee arthroplasty", "exercise", allow_widening=False, apply_retraction_filter=False,
        apply_decay=False, apply_suppression=False,
    )
    assert audit.source == "pubmed_live" and [a.pmid for a in articles] == ["123"]
    assert articles[0].abstract == "Passage."
    assert both_started.is_set(), "efetch waited for esummary to finish"


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_a_failed_metadata_request_cancels_the_passage_request(monkeypatch):
    cancelled = []

    async def handle(request: httpx.Request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name == "esummary.fcgi":
            return httpx.Response(400, json={})
        if name == "efetch.fcgi":
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled.append(name)
                raise
        return _payloads(request)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(ncbi_rate_limiter, "get_ncbi_rate_limiter", lambda: _Limiter())
    articles, audit = await asyncio.wait_for(service.PubMedService().search(
        "knee arthroplasty", "exercise", allow_widening=False, apply_retraction_filter=False,
    ), 3.0)
    assert articles == [] and audit.source == "pubmed_error"
    assert cancelled == ["efetch.fcgi"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_searches_on_one_loop_share_one_client(monkeypatch):
    built = []
    real = httpx.AsyncClient

    def factory(**kw):
        built.append(kw)
        return real(transport=httpx.MockTransport(_payloads), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    monkeypatch.setattr(ncbi_rate_limiter, "get_ncbi_rate_limiter", lambda: _Limiter())
    for _ in range(3):
        await service.PubMedService().search("knee arthroplasty", "exercise", allow_widening=False,
                                             apply_retraction_filter=False)
    assert len(built) == 1, f"{len(built)} HTTP clients (TLS handshakes) for three searches"

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
