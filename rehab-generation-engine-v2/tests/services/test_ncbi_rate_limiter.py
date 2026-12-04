"""Finding C fix — process-wide NCBI E-utilities rate limiter.

Proves the limiter spaces request starts so the sustained rate never exceeds
NCBI's per-IP cap (3/s no key, 10/s with key), that sync and async callers share
ONE budget, and that the generation NCBI chokepoint (_aget_with_retry) actually
acquires it before every request.
"""
from __future__ import annotations

import asyncio
import time

import pytest

from app.services.rehab.ncbi_rate_limiter import (
    NcbiRateLimiter,
    get_ncbi_rate_limiter,
)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── core spacing (deterministic — proves the shared monotonic budget) ────────
def test_min_interval_from_rate():
    assert NcbiRateLimiter(10.0).min_interval == pytest.approx(0.1)
    assert NcbiRateLimiter(3.0).min_interval == pytest.approx(1 / 3)


def test_reserve_spaces_slots_by_min_interval():
    lim = NcbiRateLimiter(5.0)  # 0.2s spacing
    starts = [lim._reserve() for _ in range(4)]
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    for g in gaps:
        assert g == pytest.approx(lim.min_interval, abs=1e-9)


def test_reserve_is_shared_across_callers():
    # Two "callers" hitting the SAME limiter draw from one monotonically advancing
    # budget — this is what lets sync + async share the per-IP cap.
    lim = NcbiRateLimiter(4.0)
    a1, a2 = lim._reserve(), lim._reserve()
    assert a2 - a1 == pytest.approx(lim.min_interval, abs=1e-9)


def test_rejects_nonpositive_rate():
    with pytest.raises(ValueError):
        NcbiRateLimiter(0)


# ── real async concurrency: N gathered acquisitions are throttled ────────────
def test_concurrent_async_acquisitions_are_serialized_to_the_rate():
    lim = NcbiRateLimiter(50.0)  # 20ms spacing — fast but measurable
    n = 5

    async def run():
        t0 = time.monotonic()
        await asyncio.gather(*(lim.acquire_async() for _ in range(n)))
        return time.monotonic() - t0

    elapsed = _run(run())
    # N acquisitions spaced 20ms apart -> at least (N-1)*20ms of enforced spacing.
    assert elapsed >= (n - 1) * lim.min_interval * 0.9
    # ...and not absurdly more (no accidental full serialization blowup).
    assert elapsed < (n + 3) * lim.min_interval


def test_uncontended_acquire_does_not_block():
    lim = NcbiRateLimiter(3.0)

    async def run():
        t0 = time.monotonic()
        await lim.acquire_async()  # first call: slot is immediately available
        return time.monotonic() - t0

    assert _run(run()) < 0.05


# ── rate reflects NCBI_API_KEY presence ──────────────────────────────────────
def test_singleton_rate_reflects_api_key(monkeypatch):
    import app.services.rehab.ncbi_rate_limiter as mod

    # Remove the test-wide override so key presence drives the rate.
    monkeypatch.delenv("NCBI_MAX_REQUESTS_PER_SECOND", raising=False)

    monkeypatch.setattr(mod, "_ncbi_key_present", lambda: True)
    get_ncbi_rate_limiter.cache_clear()
    assert get_ncbi_rate_limiter().min_interval == pytest.approx(0.1)  # 10/s

    monkeypatch.setattr(mod, "_ncbi_key_present", lambda: False)
    get_ncbi_rate_limiter.cache_clear()
    assert get_ncbi_rate_limiter().min_interval == pytest.approx(1 / 3)  # 3/s

    get_ncbi_rate_limiter.cache_clear()


def test_env_override_wins_over_key_derivation(monkeypatch):
    import app.services.rehab.ncbi_rate_limiter as mod

    monkeypatch.setenv("NCBI_MAX_REQUESTS_PER_SECOND", "25")
    monkeypatch.setattr(mod, "_ncbi_key_present", lambda: False)
    get_ncbi_rate_limiter.cache_clear()
    assert get_ncbi_rate_limiter().min_interval == pytest.approx(1 / 25)
    get_ncbi_rate_limiter.cache_clear()


# ── integration: the generation NCBI chokepoint acquires the limiter ─────────
@pytest.mark.usefixtures("reviewed_pubmed_transport")
def test_aget_with_retry_acquires_the_limiter(monkeypatch):
    import app.services.rehab.ncbi_rate_limiter as mod
    from app.services.rehab import pubmed_service

    calls = {"acquired_before_get": None, "acquire": 0, "get": 0}

    class _SpyLimiter:
        async def acquire_async(self, max_wait=None):
            calls["acquire"] += 1
            if calls["acquired_before_get"] is None:
                calls["acquired_before_get"] = calls["get"] == 0

    class _Resp:
        status_code = 200

    class _Client:
        async def get(self, url, params=None):
            calls["get"] += 1
            return _Resp()

    monkeypatch.setattr(mod, "get_ncbi_rate_limiter", lambda: _SpyLimiter())

    resp = _run(pubmed_service._aget_with_retry(_Client(), "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={}))
    assert resp.status_code == 200
    assert calls["acquire"] == 1
    assert calls["get"] == 1
    assert calls["acquired_before_get"] is True  # throttle happens BEFORE the request

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
