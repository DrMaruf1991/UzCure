"""The shared rate-limit counter must be exact under real concurrency.

WHY THIS FILE EXISTS
--------------------
Both rate limiters counted in per-process memory, so with N app instances the
effective limit was N x the configured one — "5 login attempts per minute"
becomes 5N. The app runs at one instance today (verified live 2026-07-26:
numberOfWorkers=1, no autoscale rules), which is the ONLY reason that was
correct. This backend is what makes the limit hold when it is not.

A shared counter is only worth having if it is EXACT. The classic way to get
this wrong is SELECT-then-UPDATE: two concurrent requests both read 4, both
write 5, and one hit vanishes. Under a brute-force attempt that is the
difference between blocking and not. So the central test here hammers one key
from many threads at once and asserts the count is exactly the number of hits —
against a real Postgres, because that race cannot be reproduced against a mock.

Runs on the PostgreSQL named by TEST_DATABASE_URL (F-07: one variable for every PG
test), in the conftest's per-module scratch database; without it there is no
PostgreSQL and the module skips rather than passing vacuously.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, text

from app.core.rate_limit_pg import (
    SUPPORTED_STRATEGIES,
    PostgresRateLimitStorage,
    assert_strategy_supported,
)

pytestmark = [pytest.mark.integration]


@pytest.fixture(scope="module")
def dsn(pg_scratch_database) -> str:
    return pg_scratch_database

DDL = """
CREATE TABLE IF NOT EXISTS rate_limit_counters (
    key TEXT PRIMARY KEY,
    count BIGINT NOT NULL DEFAULT 0,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rate_limit_counters_expires_at
    ON rate_limit_counters (expires_at);
"""


@pytest.fixture(scope="module")
def storage(dsn) -> PostgresRateLimitStorage:
    engine = create_engine(dsn, future=True)
    with engine.begin() as c:
        for stmt in filter(None, (s.strip() for s in DDL.split(";"))):
            c.execute(text(stmt))
    engine.dispose()
    return PostgresRateLimitStorage(dsn)


@pytest.fixture(autouse=True)
def _clean(storage: PostgresRateLimitStorage):
    storage.reset()
    yield
    storage.reset()


def test_the_store_is_reachable(storage):
    assert storage.check() is True


def test_incr_counts_up_and_get_agrees(storage):
    for expected in (1, 2, 3):
        assert storage.incr("k", 60) == expected
    assert storage.get("k") == 3


def test_concurrent_hits_on_one_key_lose_nothing(storage):
    """THE TEST THAT JUSTIFIES THIS BACKEND.

    SELECT-then-UPDATE would drop hits here: concurrent callers read the same
    value and write the same increment. A single INSERT ... ON CONFLICT DO
    UPDATE ... RETURNING takes a row lock, so every hit is counted exactly once.

    A dropped hit under a credential-stuffing attempt is the difference between
    the limiter blocking and not blocking.
    """
    hits = 400
    workers = 24

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: storage.incr("hot", 60), range(hits)))

    assert storage.get("hot") == hits, "a concurrent hit was lost — the counter is not atomic"
    # Every caller must also have observed a DISTINCT running total, or two
    # callers could each believe they were the Nth request and both be allowed.
    assert sorted(results) == list(range(1, hits + 1))


def test_the_window_does_not_slide_forward_on_every_hit(storage):
    """A busy key must still reset.

    Refreshing `expires_at` on each hit is an easy and catastrophic variant: a
    user under sustained traffic would never get a fresh window and would be
    locked out permanently.
    """
    storage.incr("win", 2)
    first_expiry = storage.get_expiry("win")
    time.sleep(0.3)
    storage.incr("win", 2)
    assert storage.get_expiry("win") == pytest.approx(first_expiry, abs=0.05)


def test_a_hit_after_expiry_starts_a_fresh_window(storage):
    assert storage.incr("exp", 1) == 1
    assert storage.incr("exp", 1) == 2
    time.sleep(1.2)
    assert storage.incr("exp", 1) == 1, "the window must reset once it has passed"


def test_get_and_get_expiry_ignore_an_expired_row(storage):
    storage.incr("stale", 1)
    time.sleep(1.2)
    assert storage.get("stale") == 0
    # An absent window must read as "resets now", never as a future lockout.
    assert storage.get_expiry("stale") == pytest.approx(time.time(), abs=2.0)


def test_clear_and_reset_remove_counters(storage):
    storage.incr("a", 60)
    storage.incr("b", 60)
    storage.clear("a")
    assert storage.get("a") == 0
    assert storage.get("b") == 1
    assert storage.reset() >= 1
    assert storage.get("b") == 0


def test_purge_removes_only_expired_rows(storage):
    storage.incr("short", 1)
    storage.incr("long", 300)
    time.sleep(1.2)
    removed = storage.purge_expired()
    assert removed == 1
    assert storage.get("long") == 1


def test_keys_are_isolated_from_each_other(storage):
    """Two different limits must never share a counter."""
    storage.incr("LIMITER/1.2.3.4/5/1/minute", 60)
    storage.incr("LIMITER/1.2.3.4/5/1/minute", 60)
    storage.incr("LIMITER/9.9.9.9/5/1/minute", 60)
    assert storage.get("LIMITER/1.2.3.4/5/1/minute") == 2
    assert storage.get("LIMITER/9.9.9.9/5/1/minute") == 1


def test_a_dead_database_fails_open_but_reports_degraded(storage):
    """Failing open is deliberate; failing open SILENTLY is not.

    A limiter that 500s the login endpoint because its counter store hiccuped
    turns a protective control into an outage. The compensating requirement is
    that the degradation is visible — `condition()` feeds /health.
    """
    broken = PostgresRateLimitStorage(
        "postgresql://nobody:nobody@127.0.0.1:1/none_existent_db"  # pragma: allowlist secret
    )

    assert broken.incr("k", 60) == 0, "must fail open"
    assert broken.check() is False

    cond = broken.condition()
    assert cond["degraded"] is True
    assert cond["backend"] == "postgres"
    assert cond["last_error"], "a swallowed error must still be reported"


def test_recovery_clears_the_degraded_flag(storage):
    storage.degraded_since = time.time() - 5
    storage.last_error = "stale"
    storage.incr("recover", 60)
    assert storage.condition()["degraded"] is False


def test_an_unsupported_strategy_is_refused_loudly(storage):
    """moving-window needs a row per request against the clinical database.

    Refusing at startup beats approximating it, and beats failing deep inside
    the first rate-limited request.
    """
    assert "fixed-window" in SUPPORTED_STRATEGIES
    assert_strategy_supported("fixed-window")

    with pytest.raises(RuntimeError, match="not supported"):
        assert_strategy_supported("moving-window")


def test_it_registers_itself_for_the_postgresql_scheme(dsn):
    """slowapi resolves storage by URI; an unregistered scheme is a hard error."""
    from limits.storage import storage_from_string

    store = storage_from_string(dsn)
    assert isinstance(store, PostgresRateLimitStorage)


def test_end_to_end_through_the_limits_fixed_window_strategy(storage):
    """The whole point: a real limiter, over this storage, blocks at the limit.

    Testing the storage alone would leave the integration untested — and the
    integration is where "the fix exists but isn't wired" lives.
    """
    from limits import RateLimitItemPerMinute
    from limits.strategies import FixedWindowRateLimiter

    limiter = FixedWindowRateLimiter(storage)
    item = RateLimitItemPerMinute(5)

    allowed = [limiter.hit(item, "203.0.113.9") for _ in range(7)]

    assert allowed[:5] == [True] * 5
    assert allowed[5:] == [False, False], "the 6th and 7th hits must be refused"
