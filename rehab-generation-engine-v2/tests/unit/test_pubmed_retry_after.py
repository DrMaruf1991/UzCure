"""Captured staging 429 contract: Retry-After: 2 must outlive the 0.5s default."""
import asyncio
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services.rehab import ncbi_rate_limiter, pubmed_service as p


class NoWaitLimiter:
    def acquire_sync(self, max_wait=None):
        pass

    async def acquire_async(self, max_wait=None):
        pass

    def defer_sync(self, seconds):
        pass

    async def defer_async(self, seconds):
        pass


@pytest.mark.parametrize('header', ['2', 'http-date', 'invalid'])
@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_retry_respects_provider_wait_without_changing_retry_budget(monkeypatch, header):
    if header == 'http-date':
        # The provider's clock and ours are the same frozen instant, so the wait the
        # header asks for (4 s) does not shrink with however long this test takes to
        # reach the parse. Measured 2026-10-11: on a loaded machine the wall-clock
        # version computed 1.48 s, because 2.5 s passed between formatting and parsing.
        now = datetime(2026, 10, 11, 8, 0, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(p, 'time', SimpleNamespace(time=lambda: now.timestamp(), monotonic=time.monotonic))
        header = format_datetime(now + timedelta(seconds=4), usegmt=True)
        minimum = 4.0
    else:
        minimum = 2.0 if header == '2' else 0.5
    responses = [httpx.Response(429, headers={'Retry-After': header}), httpx.Response(200)]
    waits = []
    monkeypatch.setattr(ncbi_rate_limiter, 'get_ncbi_rate_limiter', lambda: NoWaitLimiter())
    monkeypatch.setattr(p, '_NCBI_RETRY_BASE_DELAY', 0.5)

    class AsyncClient:
        async def get(self, *args, **kwargs):
            return responses.pop(0)

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(asyncio, 'sleep', sleep)
    result = asyncio.run(p._aget_with_retry(AsyncClient(), 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi', params={}))
    assert result.status_code == 200
    assert not responses
    assert len(waits) == 1
    assert waits[0] >= minimum


@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_final_429_still_pauses_other_requests_sharing_the_provider_budget(monkeypatch):
    deferred = []

    class Limiter(NoWaitLimiter):
        def defer_sync(self, seconds):
            deferred.append(seconds)

        async def defer_async(self, seconds):
            deferred.append(seconds)

    monkeypatch.setattr(ncbi_rate_limiter, 'get_ncbi_rate_limiter', lambda: Limiter())
    # A 429 is final when the THROTTLE budget allows no further attempt
    # (pubmed_service._ncbi_next_wait, 3a6c9f26); _NCBI_RETRY_ATTEMPTS bounds
    # only the other transient statuses now, so it no longer makes a 429 final.
    monkeypatch.setattr(p, '_NCBI_THROTTLE_MAX_ATTEMPTS', 1)
    response = httpx.Response(429, headers={'Retry-After': '2'})

    class AsyncClient:
        async def get(self, *args, **kwargs):
            return response

    result = asyncio.run(p._aget_with_retry(AsyncClient(), 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi', params={}))
    assert result.status_code == 429
    assert deferred == [2.0]

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
