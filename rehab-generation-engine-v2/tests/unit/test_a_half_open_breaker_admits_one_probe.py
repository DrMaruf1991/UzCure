"""DPB-10: a HALF_OPEN circuit admits exactly one probe, atomically.

`RedisCircuitBreaker.is_open` returned False for EVERY caller while the state was
half_open, so after a cooldown the whole backlog went to a provider that had
just been failing (the docstring promised "allow 1 test request"). The check and
the transition were also separate read-modify-write steps, so concurrent
callers could each see "open, cooldown expired" and each pass.

The engine no longer uses this breaker (its failover chain was deleted, LM-23);
the host's llm_router still does, and the engine tree carries the file.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from app.services.circuit_breaker import CircuitBreakerState, RedisCircuitBreaker


class _FakeRedis:
    """get/setex/set(nx, ex)/delete with one lock: the atomicity Redis gives."""

    def __init__(self):
        self.data: dict[str, str] = {}
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            return self.data.get(key)

    def setex(self, key, ttl, value):
        with self.lock:
            self.data[key] = value

    def set(self, key, value, nx=False, ex=None):
        with self.lock:
            if nx and key in self.data:
                return None
            self.data[key] = value
            return True

    def delete(self, key):
        with self.lock:
            self.data.pop(key, None)


def _expired_open(breaker: RedisCircuitBreaker) -> None:
    opened = (datetime.now(timezone.utc) - timedelta(seconds=breaker.cooldown_seconds + 5)).isoformat()
    breaker._set_state(CircuitBreakerState(failures=3, state="open", opened_at=opened))


@pytest.mark.parametrize("backend", ["memory", "redis"])
def test_after_cooldown_exactly_one_concurrent_caller_is_admitted(backend):
    breaker = RedisCircuitBreaker("p", cooldown_seconds=60, redis_client=_FakeRedis() if backend == "redis" else None)
    _expired_open(breaker)

    barrier = threading.Barrier(8)
    admitted: list[bool] = []

    def caller():
        barrier.wait()
        admitted.append(not breaker.is_open)

    threads = [threading.Thread(target=caller) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert admitted.count(True) == 1, admitted


@pytest.mark.parametrize("backend", ["memory", "redis"])
def test_the_probe_outcome_releases_the_lease(backend):
    breaker = RedisCircuitBreaker("p", cooldown_seconds=60, redis_client=_FakeRedis() if backend == "redis" else None)
    _expired_open(breaker)
    assert breaker.is_open is False  # the probe
    assert breaker.is_open is True  # everyone else waits for its outcome
    breaker.record_success()
    assert breaker.is_open is False
    assert breaker.is_open is False  # closed: every caller passes

    _expired_open(breaker)
    assert breaker.is_open is False  # a new probe
    breaker.record_failure()
    assert breaker.is_open is True  # re-opened with a fresh cooldown
