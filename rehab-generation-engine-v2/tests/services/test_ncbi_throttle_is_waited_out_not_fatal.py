"""A PubMed 429 is NCBI asking the caller to slow down; it is waited out, within a bound.

NCBI allows 3 requests per second per IP without an API key. Staging has no key,
and staging, production and host-side evaluation runs share one outbound IP while
each paces itself against its own budget, so bursts of 429 are normal under load
(audit D: 39 of 346 recorded NCBI requests answered 429). `_aget_with_retry` gave a
429 three attempts inside about 3.5 s and then handed the 429 to its caller, which
raised; the retriever turned that into EvidenceSourceUnreachable and the job
stopped after its paid assess call (Codex evaluation `proof-policy-simple-uz`,
2026-10-01: one esummary answered 429 three times, the run died at 23.2 s). The
module header still says the failure was "fail-open".

A throttle is now retried while a bounded time budget lasts, honouring Retry-After
and the shared limiter; other transient statuses keep their three attempts.
Offline: a fake HTTP client and a recording sleep; no network.
"""

from __future__ import annotations

import asyncio

import pytest


class _Resp:
    def __init__(self, status: int, retry_after: str | None = None):
        self.status_code = status
        self.headers = {"retry-after": retry_after} if retry_after else {}


class _Client:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.gets = 0

    async def get(self, url, params=None):
        self.gets += 1
        status = self.statuses.pop(0) if self.statuses else self.final
        return _Resp(status)

    final = 200


class _Limiter:
    def __init__(self):
        self.deferred = []

    async def acquire_async(self, max_wait=None):
        return None

    async def defer_async(self, seconds):
        self.deferred.append(seconds)


@pytest.fixture
def harness(monkeypatch):
    import app.services.rehab.ncbi_rate_limiter as limiter_module
    from app.services.rehab import pubmed_service

    limiter = _Limiter()
    slept: list[float] = []

    async def record_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(limiter_module, "get_ncbi_rate_limiter", lambda: limiter)
    # `_aget_with_retry` imports asyncio inside the function, so the real
    # module's sleep is the one it awaits.
    monkeypatch.setattr(asyncio, "sleep", record_sleep)
    return pubmed_service, slept, limiter


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_a_burst_of_429_longer_than_three_attempts_is_waited_out(harness):
    pubmed_service, slept, _ = harness
    client = _Client([429, 429, 429, 429, 200])
    response = _run(pubmed_service._aget_with_retry(client, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi", params={}))
    assert response.status_code == 200, "a fourth 429 ended the search instead of being waited out"
    assert client.gets == 5


@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_a_throttle_that_never_lifts_stops_inside_the_budget(harness):
    pubmed_service, slept, _ = harness
    client = _Client([])
    client.final = 429
    response = _run(pubmed_service._aget_with_retry(client, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={}))
    assert response.status_code == 429
    assert sum(slept) <= pubmed_service._NCBI_THROTTLE_BUDGET_S, sum(slept)
    assert client.gets <= pubmed_service._NCBI_THROTTLE_MAX_ATTEMPTS


@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_a_server_error_keeps_its_three_attempts(harness):
    pubmed_service, slept, _ = harness
    client = _Client([])
    client.final = 503
    response = _run(pubmed_service._aget_with_retry(client, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi", params={}))
    assert response.status_code == 503
    assert client.gets == pubmed_service._NCBI_RETRY_ATTEMPTS

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
