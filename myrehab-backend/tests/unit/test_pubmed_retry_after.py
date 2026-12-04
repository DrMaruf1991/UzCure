"""Captured staging 429 contract: Retry-After: 2 must outlive the 0.5s default."""
import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from app.services.rehab import ncbi_rate_limiter, pubmed_service as p


class NoWaitLimiter:
    def acquire_sync(self):
        pass

    async def acquire_async(self):
        pass

    def defer_sync(self, seconds):
        pass

    async def defer_async(self, seconds):
        pass


@pytest.mark.parametrize('asynchronous', [False, True])
@pytest.mark.parametrize('header', ['2', 'http-date', 'invalid'])
def test_retry_respects_provider_wait_without_changing_retry_budget(monkeypatch, asynchronous, header):
    if header == 'http-date':
        header = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=4), usegmt=True)
        minimum = 2.9
    else:
        minimum = 2.0 if header == '2' else 0.5
    responses = [httpx.Response(429, headers={'Retry-After': header}), httpx.Response(200)]
    waits = []
    monkeypatch.setattr(ncbi_rate_limiter, 'get_ncbi_rate_limiter', lambda: NoWaitLimiter())
    monkeypatch.setattr(p, '_NCBI_RETRY_BASE_DELAY', 0.5)

    class Client:
        def get(self, *args, **kwargs):
            return responses.pop(0)

    class AsyncClient:
        async def get(self, *args, **kwargs):
            return responses.pop(0)

    async def sleep(seconds):
        waits.append(seconds)

    if asynchronous:
        monkeypatch.setattr(asyncio, 'sleep', sleep)
        result = asyncio.run(p._aget_with_retry(AsyncClient(), 'unused', params={}))
    else:
        monkeypatch.setattr(p.time, 'sleep', waits.append)
        result = p._get_with_retry(Client(), 'unused', params={})
    assert result.status_code == 200
    assert not responses
    assert len(waits) == 1
    assert waits[0] >= minimum


@pytest.mark.parametrize('asynchronous', [False, True])
def test_final_429_still_pauses_other_requests_sharing_the_provider_budget(monkeypatch, asynchronous):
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

    class Client:
        def get(self, *args, **kwargs):
            return response

    class AsyncClient:
        async def get(self, *args, **kwargs):
            return response

    if asynchronous:
        result = asyncio.run(p._aget_with_retry(AsyncClient(), 'unused', params={}))
    else:
        result = p._get_with_retry(Client(), 'unused', params={})
    assert result.status_code == 429
    assert deferred == [2.0]
