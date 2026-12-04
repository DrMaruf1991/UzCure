"""Every evidence source reaching the pack is retraction-checked against current PubMed (EV-1).

EV-1: the local retraction log is empty (nothing in the engine writes it), so
the only working check was NCBI's own publication type ("Retracted
Publication"), read when an answer is fetched. An answer served from the
evidence cache (up to 30 days old) was never re-read, and every article was
stamped `not_listed_locally`, a status that names the empty log and hides
whether PubMed was asked. The production retriever now re-reads the current
publication types of every cached article in one ESummary request, excludes
a source retracted since, and stamps what was actually checked.

Driven through `build_evidence_retriever(db=...)`, the composition the worker
uses; the database and NCBI are in-process fakes.
"""
from __future__ import annotations

import httpx
import pytest

import app.services.rehab.ncbi_rate_limiter as ncbi_rate_limiter
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure import evidence_retriever as er
from tests.unit.retrieval_permission_fixture import retrieval_authority_store as _authority_store, reviewed_evidence
from tests.unit.test_retrieval_permission_consumers import grant_identity
from app.features.plan_generation.infrastructure.retrieval_permissions import PUBMED_CURRENT_TYPES

retrieval_authority_store = _authority_store


class _Limiter:
    async def acquire_async(self, max_wait=None):
        return None

    async def defer_async(self, seconds):
        return None


class _Query:
    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return []  # the local retraction log is empty, as on staging


class _Session:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def query(self, *args, **kwargs):
        return _Query()

    def close(self):
        return None


def _cached_row(pmid):
    return {
        "pmid": pmid, "title": "Cached trial", "journal": "J", "year": "2020",
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "abstract": "Cached passage",
        "publication_types": ["Randomized Controlled Trial"],
    }


@pytest.fixture
def production_retriever(monkeypatch, retrieval_authority_store):
    import app.db.database as database
    import app.services.cached_evidence_store as store
    import app.services.exact_pubmed_cache as exact

    monkeypatch.setattr(database, "SessionLocal", lambda: _Session())
    monkeypatch.setattr(store, "get_cached_evidence", lambda session, condition, intervention, **kwargs: {
        "results": [_cached_row("51000001"), _cached_row("51000002")]})
    monkeypatch.setattr(exact, "read_exact", lambda session, identity, **kwargs: None)
    monkeypatch.setattr(ncbi_rate_limiter, "get_ncbi_rate_limiter", lambda: _Limiter())
    monkeypatch.setattr(er, "_fixture_answered_stack", lambda: False)
    grant_identity(*retrieval_authority_store, PUBMED_CURRENT_TYPES)
    with reviewed_evidence(retrieval_authority_store, [_cached_row("51000001"), _cached_row("51000002")]) as authority:
        yield er.build_evidence_retriever(db=object(), permission_use=authority)


def _ncbi(types_by_pmid, requests):
    def handle(request: httpx.Request):
        requests.append(request.url.path.rsplit("/", 1)[-1])
        if request.url.path.endswith("esummary.fcgi"):
            return httpx.Response(200, json={"result": {
                pmid: {"uid": pmid, "pubtype": types} for pmid, types in types_by_pmid.items()}})
        return httpx.Response(500)

    return handle


def _question():
    return EvidenceQuery(condition="knee arthroplasty", domain="exercise", query_id="q1",
                         intervention="exercise", status="REQUIRED",
                         search_condition="knee arthroplasty", search_intervention="exercise")


@pytest.mark.asyncio
async def test_a_cached_source_retracted_since_is_excluded(production_retriever, monkeypatch):
    requests = []
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(_ncbi({
        "51000001": ["Randomized Controlled Trial", "Retracted Publication"],
        "51000002": ["Randomized Controlled Trial"],
    }, requests)), **kw))
    pack = await production_retriever.retrieve(_question())
    assert [a.pmid for a in pack] == ["51000002"], "a source retracted since caching reached the pack"
    assert pack[0].retraction_status == "pubmed_current"
    assert requests == ["esummary.fcgi"], "one metadata request re-reads the cached sources"
    refresh = [r for r in production_retriever.query_audit if r.get("kind") == "pubmed_retraction_refresh"]
    assert len(refresh) == 1 and refresh[0]["physical_request"] is True
    assert refresh[0]["pmids_retracted"] == ["51000001"]


@pytest.mark.asyncio
async def test_an_unreachable_refresh_never_claims_a_current_check(production_retriever, monkeypatch):
    requests = []

    def down(request):
        requests.append(request.url.path)
        return httpx.Response(503)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(down), **kw))
    import app.services.rehab.pubmed_service as service

    monkeypatch.setattr(service, "_NCBI_RETRY_BASE_DELAY", 0)
    pack = await production_retriever.retrieve(_question())
    assert [a.pmid for a in pack] == ["51000001", "51000002"], "an outage of the check is not a retraction"
    assert {a.retraction_status for a in pack} == {"check_unavailable"}


@pytest.mark.asyncio
async def test_a_pmid_pubmed_does_not_return_is_not_certified(production_retriever, monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(_ncbi({
        "51000002": ["Randomized Controlled Trial"]}, [])), **kw))
    pack = await production_retriever.retrieve(_question())
    status = {a.pmid: a.retraction_status for a in pack}
    assert status == {"51000001": "check_unavailable", "51000002": "pubmed_current"}


@pytest.mark.asyncio
async def test_a_live_answer_is_stamped_with_the_check_that_ran(monkeypatch):
    """A live answer's publication types are current; the stamp says PubMed, not the empty log."""
    from app.services.rehab.pubmed_service import ArticleResult, PubMedService, SearchAuditRecord

    async def search(self, condition, intervention, **kwargs):
        return [ArticleResult("52000001", "T", [], "J", "2024", "https://pubmed.ncbi.nlm.nih.gov/52000001/",
                              abstract="P", publication_types=["Randomized Controlled Trial"])], \
            SearchAuditRecord(condition, intervention, "q", source="pubmed_live")

    monkeypatch.setattr(PubMedService, "search", search)

    async def empty_log(pmids):
        return set()

    pack = await er.PubMedEvidenceRetriever(retraction_lookup=empty_log).retrieve(_question())
    assert [a.retraction_status for a in pack] == ["pubmed_current"]
