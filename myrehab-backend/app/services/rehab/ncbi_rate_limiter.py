"""NCBI E-utilities pacing shared by all workers using the same Redis budget.

NCBI enforces a per-IP request-rate cap on E-utilities: 3 requests/second without
an API key, 10 requests/second with one. Nothing previously throttled outbound
NCBI calls, so a burst — e.g. the plan-generation evidence fan-out, which now
issues its exercise / supplement / drug retrievals CONCURRENTLY (asyncio.gather)
— could exceed the cap and earn HTTP 429s or an IP block. (The PMID verifier
already documents this exact failure: NCBI returns an error envelope "API rate
limit exceeded" when unthrottled without a key.)

This limiter spaces the START of every NCBI request so the sustained rate never
exceeds the cap, shared across the async (generation hot path) and sync
(background) callers so they all draw from ONE budget.

Without Redis, the local limiter is suitable only for a single process.
Deployments sharing an egress IP must share NCBI_RATE_LIMIT_REDIS_URL (or
REDIS_URL) and NCBI_RATE_LIMIT_SCOPE. No patient data or raw API keys are stored.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import threading
import time
from functools import lru_cache

# NCBI documented E-utilities limits (requests/second).
_RATE_WITH_KEY = 10.0
_RATE_WITHOUT_KEY = 3.0


class NcbiRateLimiter:
    """Min-interval limiter: guarantees successive request STARTS are spaced
    ``>= 1 / rate_per_sec`` apart, so the sustained rate never exceeds the cap.

    The reservation (a read + update of the next-allowed timestamp) runs under a
    ``threading.Lock`` held for microseconds only — never across the wait — so
    async callers (which then ``await asyncio.sleep``) and sync callers (which
    ``time.sleep``) share ONE monotonic budget without an async caller ever
    blocking the event loop on I/O or a sleep.
    """

    def __init__(self, rate_per_sec: float) -> None:
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be > 0")
        self._min_interval = 1.0 / rate_per_sec
        self._lock = threading.Lock()
        self._next_allowed = 0.0  # time.monotonic() timestamp of the next free slot

    @property
    def min_interval(self) -> float:
        return self._min_interval

    def _reserve(self) -> float:
        """Claim the next slot; return the monotonic time the caller may proceed."""
        with self._lock:
            now = time.monotonic()
            start = self._next_allowed if self._next_allowed > now else now
            self._next_allowed = start + self._min_interval
            return start

    async def acquire_async(self) -> None:
        """Re-check grants so a provider cooldown also delays waiting callers."""
        while True:
            delay = self._delay()
            if delay <= 0:
                return
            await asyncio.sleep(delay)

    def acquire_sync(self) -> None:
        """Block until a grant is available, including provider cooldowns."""
        while True:
            delay = self._delay()
            if delay <= 0:
                return
            time.sleep(delay)

    def _delay(self) -> float:
        with self._lock:
            now = time.monotonic()
            if self._next_allowed > now:
                return self._next_allowed - now
            self._next_allowed = now + self._min_interval
            return 0.0

    def defer_sync(self, seconds: float) -> None:
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError('cooldown must be finite and nonnegative')
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.monotonic() + seconds)

    async def defer_async(self, seconds: float) -> None:
        self.defer_sync(seconds)


class SharedNcbiRateLimiter:
    """Grant, rather than reserve, a slot atomically using Redis server time.

    Waiting callers re-check after waking, so delayed workers cannot dispatch
    a burst of overdue reservations. Redis failure propagates before HTTP I/O;
    falling back to a separate process budget would recreate the original bug.
    """

    _ACQUIRE = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000000 + tonumber(t[2])
local next_at = tonumber(redis.call('GET', KEYS[1]) or '0')
if next_at > now then return next_at - now end
redis.call('SET', KEYS[1], tostring(now + tonumber(ARGV[1])), 'PX', ARGV[2])
return 0
"""

    _DEFER = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000000 + tonumber(t[2])
local next_at = tonumber(redis.call('GET', KEYS[1]) or '0')
local blocked_until = now + tonumber(ARGV[1])
if blocked_until > next_at then
  redis.call('SET', KEYS[1], tostring(blocked_until), 'PX', ARGV[2])
end
return 0
"""

    def __init__(self, rate_per_sec: float, client, key: str) -> None:
        if not math.isfinite(rate_per_sec) or rate_per_sec <= 0:
            raise ValueError('rate_per_sec must be finite and > 0')
        self._min_interval = 1.0 / rate_per_sec
        # Small headroom for network jitter at the provider's receipt boundary.
        self._interval_us = math.ceil(self._min_interval * 1_100_000)
        self._ttl_ms = max(60_000, math.ceil(self._interval_us / 1000) * 2)
        self._client = client
        self._key = key

    @property
    def min_interval(self) -> float:
        return self._min_interval

    def _delay(self) -> float:
        return float(self._client.eval(
            self._ACQUIRE, 1, self._key, self._interval_us, self._ttl_ms
        )) / 1_000_000

    async def acquire_async(self) -> None:
        while True:
            delay = await asyncio.to_thread(self._delay)
            if delay <= 0:
                return
            await asyncio.sleep(delay)

    def acquire_sync(self) -> None:
        while True:
            delay = self._delay()
            if delay <= 0:
                return
            time.sleep(delay)

    def defer_sync(self, seconds: float) -> None:
        """A 429 applies to the shared provider identity, including other workers."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError('cooldown must be finite and nonnegative')
        delay_us = math.ceil(seconds * 1_000_000)
        ttl_ms = max(self._ttl_ms, math.ceil(seconds * 1000) + 60_000)
        self._client.eval(self._DEFER, 1, self._key, delay_us, ttl_ms)

    async def defer_async(self, seconds: float) -> None:
        await asyncio.to_thread(self.defer_sync, seconds)


def _ncbi_key_present() -> bool:
    try:
        from app.core.config import get_settings

        return bool(getattr(get_settings(), "NCBI_API_KEY", "") or "")
    except Exception:  # noqa: BLE001 — absent/unloadable config -> conservative 3/s
        return False


def _effective_rate() -> float:
    """Requests/second the limiter enforces.

    ``NCBI_MAX_REQUESTS_PER_SECOND`` (if a positive number) overrides everything —
    an ops knob to tune or effectively disable throttling (e.g. a large value in
    tests, or when a proxy already rate-limits). Otherwise the NCBI documented
    cap: 10/s when an API key is configured, 3/s without.
    """
    import os

    raw = os.environ.get("NCBI_MAX_REQUESTS_PER_SECOND")
    if raw:
        try:
            override = float(raw)
        except ValueError:
            override = 0.0
        if override > 0:
            return override
    return _RATE_WITH_KEY if _ncbi_key_present() else _RATE_WITHOUT_KEY


@lru_cache(maxsize=1)
def get_ncbi_rate_limiter() -> NcbiRateLimiter | SharedNcbiRateLimiter:
    """Process-wide singleton. Rate is resolved once at first use (see
    _effective_rate); it does not change within a process. Tests reset via
    get_ncbi_rate_limiter.cache_clear()."""
    url = os.environ.get('NCBI_RATE_LIMIT_REDIS_URL') or os.environ.get('REDIS_URL')
    if not url:
        return NcbiRateLimiter(_effective_rate())
    import redis
    from app.core.config import get_settings

    settings = get_settings()
    if not os.environ.get('NCBI_RATE_LIMIT_REDIS_URL'):
        url = settings.build_redis_url()
    api_key = getattr(settings, 'NCBI_API_KEY', '') or ''
    identity = hashlib.sha256(api_key.encode()).hexdigest() if api_key else 'unkeyed-egress'
    scope = os.environ.get('NCBI_RATE_LIMIT_SCOPE', 'default')
    client = redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)
    return SharedNcbiRateLimiter(_effective_rate(), client, f'ncbi:pacing:{scope}:{identity}')
