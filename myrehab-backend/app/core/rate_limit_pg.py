"""Postgres-backed SHARED rate-limit storage.

WHY THIS EXISTS
---------------
Both rate limiters in this app counted in per-process memory:

  * ``core.rate_limit.limiter`` — the slowapi decorators guarding 17 endpoints,
    including login (5/min), OTP (3/min — SMS costs money) and AI plan
    generation (10/hour),
  * ``core.rate_middleware.RateLimiterManager`` — the path-based middleware.

In-memory counters live in one worker process, so with N app instances the real
limit is N x the configured one: "5 login attempts per minute" becomes 5N. The
app runs at one instance today (verified 2026-07-26: numberOfWorkers=1, no
autoscale rules), which is the ONLY reason that was correct. The failure mode is
not a crash — it is brute-force protection silently weakening the day someone
scales out, with nothing anywhere saying so.

WHY POSTGRES AND NOT REDIS
--------------------------
Redis is the textbook choice: purpose-built, O(1) ``INCR`` with TTL. It is not
used here because no Redis is provisioned and adding one is a cost and
provisioning decision. Postgres is already the primary datastore, already
highly available, and at this workload the added write volume is immaterial:
the limits that actually need cross-instance correctness are auth, OTP and plan
generation, which are low-QPS by nature.

Two properties make the Postgres version genuinely correct rather than a
workaround:

  * Every counter update is ONE statement — ``INSERT ... ON CONFLICT DO UPDATE
    ... RETURNING`` — so concurrent hits serialise on the row and the count can
    never be lost to a read-modify-write race. This is proven by a concurrency
    test against a real Postgres, not asserted in a comment.
  * Windows are evaluated with the SERVER's ``now()``, so every instance agrees
    on time. In-memory counters trust each process's own clock.

WHAT THIS DELIBERATELY DOES NOT DO
----------------------------------
Only the fixed-window strategy is supported — the ``limits`` default and the one
slowapi uses. ``moving-window`` requires storing one row per request (an
unbounded write log), which is the wrong trade against a clinical database.
Selecting an unsupported strategy fails LOUDLY at startup via
``assert_strategy_supported`` rather than silently degrading, because a rate
limiter that quietly stops limiting is the exact class of defect this module
exists to remove.

SLOWAPI IS SYNCHRONOUS
----------------------
slowapi 0.x has no async storage path (no ``await`` on the limiter, no ``aio``
usage), so storage is called synchronously inside the request. Each rate-limited
request therefore costs one database round-trip on the event loop. That is a
property of slowapi, not of this backend — a Redis storage through slowapi
blocks identically. The connection pool here is deliberately separate and small
so that cost can never consume the clinical pool.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from limits.storage import Storage
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)

TABLE_NAME = "rate_limit_counters"

# Strategies this backend implements. `limits` also offers moving-window and
# sliding-window-counter; see the module docstring for why they are refused
# rather than approximated.
SUPPORTED_STRATEGIES = frozenset({"fixed-window"})


# Counter updates are tiny and short-lived. A separate, small pool means a burst
# of rate-limit checks can never exhaust the pool the clinical queries use —
# which would turn a protective control into an outage.
#
# Sized from the SAME budget as the application pool, never hardcoded. A fixed 5+5
# here was worth 10 connections per process while the budget only reserved 2, so
# at 2 instances x 2 workers the real demand was 4 x (8 + 10) = 72 against
# myrehab-pg's max_connections of 50 — and the residual "A database error
# occurred" 500s under load were exactly that. Two pools against one server must
# be budgeted together or the total overshoots while each part looks reasonable.
def _pool_limits() -> tuple[int, int]:
    try:
        from app.db.database import compute_pool_budget

        reserve = int(compute_pool_budget().get("rate_limit_reserve") or 2)
    except Exception:  # noqa: BLE001 — never let sizing break rate limiting
        reserve = 2
    reserve = max(1, reserve)
    size = max(1, reserve // 2)
    return size, max(0, reserve - size)


_POOL_SIZE, _MAX_OVERFLOW = _pool_limits()
_CONNECT_TIMEOUT_S = 3
_STATEMENT_TIMEOUT_MS = 2000

# Expired rows are deleted opportunistically, once every N writes, so the table
# cannot grow without bound if no scheduled purge runs. Cheap: one indexed
# DELETE against `expires_at`.
_PURGE_EVERY_N_WRITES = 500


class RateLimitStorageUnavailable(RuntimeError):
    """The counter store could not be reached."""


class PostgresRateLimitStorage(Storage):
    """A `limits` storage backend that counts in Postgres.

    Registered for the ``postgresql://`` family via ``STORAGE_SCHEME``;
    ``limits.storage.Storage.__init_subclass__`` performs the registration, so
    ``storage_from_string("postgresql://...")`` resolves here.
    """

    STORAGE_SCHEME = ["postgresql", "postgres", "postgresql+psycopg2", "postgresql+psycopg"]

    def __init__(self, uri: str, **options: Any) -> None:
        super().__init__(uri, **options)
        self._uri = uri
        self._engine: Engine | None = None
        self._lock = threading.Lock()
        self._writes_since_purge = 0
        # Set when a database error is swallowed so the request can proceed.
        # Read by the health self-report: failing open is defensible, failing
        # open SILENTLY is not.
        self.degraded_since: float | None = None
        self.last_error: str = ""

    @property
    def base_exceptions(self) -> type[Exception] | tuple[type[Exception], ...]:
        """Errors `limits` should treat as storage failures rather than bugs.

        Required by the Storage ABC. Every database error is already caught and
        failed open inside this class, so in practice `limits` never sees one —
        but declaring the real type keeps that true if a future method forgets.
        """
        return SQLAlchemyError

    # ── engine ──────────────────────────────────────────────────────────────
    @property
    def engine(self) -> Engine:
        if self._engine is None:
            with self._lock:
                if self._engine is None:
                    self._engine = create_engine(
                        self._uri,
                        pool_size=_POOL_SIZE,
                        max_overflow=_MAX_OVERFLOW,
                        pool_pre_ping=True,
                        pool_recycle=1800,
                        future=True,
                        connect_args={"connect_timeout": _CONNECT_TIMEOUT_S},
                    )
        return self._engine

    def _mark_degraded(self, exc: BaseException) -> None:
        if self.degraded_since is None:
            self.degraded_since = time.time()
        self.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.error("rate_limit_storage_unavailable failing_open error=%s", self.last_error)

    def _mark_healthy(self) -> None:
        if self.degraded_since is not None:
            logger.info("rate_limit_storage_recovered")
        self.degraded_since = None
        self.last_error = ""

    # ── limits.Storage contract ─────────────────────────────────────────────
    def incr(self, key: str, expiry: int, amount: int = 1) -> int:
        """Consume `amount` against `key`, creating the window if absent/expired.

        ONE statement. `ON CONFLICT DO UPDATE` takes a row lock, so concurrent
        callers serialise and no increment is lost — the read-modify-write race
        that a naive SELECT-then-UPDATE would have.

        `limits` gives a key with no time component (verified:
        `RateLimitItemPerMinute(5).key_for("ip")` is stable across windows), so
        the WINDOW IS OWNED HERE: the first hit stamps `expires_at`, later hits
        do not extend it, and a hit after expiry restarts the count at `amount`.
        Getting that wrong in the other direction — refreshing `expires_at` on
        every hit — would make a busy key never reset and lock a user out
        forever.
        """
        sql = text(
            f"""
            INSERT INTO {TABLE_NAME} AS t (key, count, expires_at)
            VALUES (:key, :amount, now() + make_interval(secs => :expiry))
            ON CONFLICT (key) DO UPDATE SET
                count = CASE
                    WHEN t.expires_at <= now() THEN :amount
                    ELSE t.count + :amount
                END,
                expires_at = CASE
                    WHEN t.expires_at <= now() THEN now() + make_interval(secs => :expiry)
                    ELSE t.expires_at
                END
            RETURNING count
            """
        )
        try:
            with self.engine.begin() as conn:
                conn.execute(text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
                value = conn.execute(
                    sql, {"key": key, "amount": int(amount), "expiry": int(expiry)}
                ).scalar_one()
            self._mark_healthy()
            self._maybe_purge()
            return int(value)
        except Exception as exc:  # noqa: BLE001 — see fail-open rationale below
            # FAIL OPEN. A rate limiter that 500s the login endpoint when its
            # counter store hiccups converts a protective control into an
            # outage. 0 reads as "well under the limit" to every strategy.
            # Silence is the part that would be unacceptable: the error is
            # logged and surfaced through `condition()`.
            self._mark_degraded(exc)
            return 0

    def get(self, key: str) -> int:
        sql = text(
            f"SELECT count FROM {TABLE_NAME} WHERE key = :key AND expires_at > now()"  # noqa: S608
        )
        try:
            with self.engine.connect() as conn:
                row = conn.execute(sql, {"key": key}).scalar()
            self._mark_healthy()
            return int(row or 0)
        except Exception as exc:  # noqa: BLE001
            self._mark_degraded(exc)
            return 0

    def get_expiry(self, key: str) -> float:
        """Unix timestamp when `key`'s window ends; now() when there is none.

        `limits` uses this for Retry-After / reset headers, so an absent key must
        read as "resets immediately", never as a far-future lockout.
        """
        sql = text(
            f"SELECT EXTRACT(EPOCH FROM expires_at) FROM {TABLE_NAME} "  # noqa: S608
            "WHERE key = :key AND expires_at > now()"
        )
        try:
            with self.engine.connect() as conn:
                row = conn.execute(sql, {"key": key}).scalar()
            self._mark_healthy()
            return float(row) if row is not None else time.time()
        except Exception as exc:  # noqa: BLE001
            self._mark_degraded(exc)
            return time.time()

    def check(self) -> bool:
        """Is the counter store reachable? Drives the health self-report."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            self._mark_healthy()
            return True
        except Exception as exc:  # noqa: BLE001
            self._mark_degraded(exc)
            return False

    def reset(self) -> int | None:
        try:
            with self.engine.begin() as conn:
                return int(conn.execute(text(f"DELETE FROM {TABLE_NAME}")).rowcount)  # noqa: S608
        except Exception as exc:  # noqa: BLE001
            self._mark_degraded(exc)
            return None

    def clear(self, key: str) -> None:
        try:
            with self.engine.begin() as conn:
                conn.execute(text(f"DELETE FROM {TABLE_NAME} WHERE key = :key"), {"key": key})  # noqa: S608
        except Exception as exc:  # noqa: BLE001
            self._mark_degraded(exc)

    # ── housekeeping ────────────────────────────────────────────────────────
    def purge_expired(self) -> int:
        """Delete rows whose window has passed. Returns the number removed."""
        try:
            with self.engine.begin() as conn:
                return int(
                    conn.execute(
                        text(f"DELETE FROM {TABLE_NAME} WHERE expires_at <= now()")  # noqa: S608
                    ).rowcount
                )
        except Exception as exc:  # noqa: BLE001
            self._mark_degraded(exc)
            return 0

    def _maybe_purge(self) -> None:
        """Bound table growth without depending on an external scheduler.

        A counter table that only ever grows is how this kind of backend becomes
        an incident six months later. Deterministic (every Nth write), not
        random, so its cost is predictable and testable.
        """
        self._writes_since_purge += 1
        if self._writes_since_purge < _PURGE_EVERY_N_WRITES:
            return
        self._writes_since_purge = 0
        removed = self.purge_expired()
        if removed:
            logger.info("rate_limit_counters_purged rows=%s", removed)

    # ── self-report ─────────────────────────────────────────────────────────
    def condition(self) -> dict[str, Any]:
        """What this store is actually doing right now."""
        return {
            "backend": "postgres",
            "shared": True,
            "degraded": self.degraded_since is not None,
            "degraded_since": self.degraded_since,
            "last_error": self.last_error,
        }


# ── instance registry ───────────────────────────────────────────────────────
# Turning the shared backend ON is a decision someone has to remember to make
# when the app scales out. Relying on memory is how the original defect was born.
# Instead every process registers itself in the SAME counters table, so the app
# can COUNT how many instances are actually live and assert that per-process
# limits are only in use when there is exactly one. One tiny upsert per process
# per minute — not per request.
_INSTANCE_KEY_PREFIX = "INSTANCE/"
_INSTANCE_TTL_S = 180
_INSTANCE_REFRESH_S = 60
_last_instance_beat: float = 0.0
_instance_beat_lock = threading.Lock()


def instance_id() -> str:
    """Stable identity for this worker process.

    Prefers the explicitly configured replica id; falls back to host:pid so the count is
    still meaningful off-platform.
    """
    import os
    import socket

    identity = (os.getenv("UZCURE_INSTANCE_ID") or "").strip()
    if identity:
        return identity[:64]
    return f"{socket.gethostname()[:40]}:{os.getpid()}"


def heartbeat_instance(storage: PostgresRateLimitStorage) -> None:
    """Record that this process is alive, at most once per _INSTANCE_REFRESH_S."""
    global _last_instance_beat
    now = time.monotonic()
    with _instance_beat_lock:
        if now - _last_instance_beat < _INSTANCE_REFRESH_S:
            return
        _last_instance_beat = now
    # A fresh TTL each beat is correct here (unlike a rate-limit window): this
    # is liveness, not a quota.
    storage.clear(f"{_INSTANCE_KEY_PREFIX}{instance_id()}")
    storage.incr(f"{_INSTANCE_KEY_PREFIX}{instance_id()}", _INSTANCE_TTL_S, 1)


def count_live_instances(storage: PostgresRateLimitStorage) -> int:
    """How many app instances have checked in recently. 0 when unknown."""
    try:
        with storage.engine.connect() as conn:
            return int(
                conn.execute(
                    text(
                        f"SELECT count(*) FROM {TABLE_NAME} "  # noqa: S608
                        "WHERE key LIKE :p AND expires_at > now()"
                    ),
                    {"p": f"{_INSTANCE_KEY_PREFIX}%"},
                ).scalar()
                or 0
            )
    except Exception as exc:  # noqa: BLE001
        storage._mark_degraded(exc)
        return 0


class PostgresBackedLimiter:
    """The middleware limiter, backed by the same shared counters.

    `core.rate_middleware` has its own limiter interface, separate from
    `limits`. If only the slowapi decorators moved to shared storage, the
    middleware would still count per process — the two limiters would disagree,
    which is precisely the split-brain state `rate_limiter_condition()` reports
    as a defect. Both move together or neither does.

    Unlike the slowapi path, this one is genuinely async, so the database call
    goes to a worker thread instead of blocking the event loop.
    """

    # Matches RedisRateLimiter's contract: the full limit, not the degraded
    # failsafe. Shared counters are not a degraded mode.
    def __init__(self, storage: PostgresRateLimitStorage) -> None:
        self._storage = storage

    async def check_rate_limit(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        import asyncio

        count = await asyncio.to_thread(self._storage.incr, f"MW/{key}", window_seconds, 1)
        # `incr` returns 0 only when it failed open; treat that as allowed and
        # let condition() carry the degradation.
        if count == 0:
            return True, 0
        return count <= limit, count

    async def block_ip(self, ip: str, duration_seconds: int) -> None:
        import asyncio

        await asyncio.to_thread(self._storage.incr, f"BLOCK/{ip}", duration_seconds, 1)

    async def is_blocked(self, ip: str) -> bool:
        import asyncio

        return bool(await asyncio.to_thread(self._storage.get, f"BLOCK/{ip}"))

    def is_connected(self) -> bool:
        return self._storage.check()


def assert_strategy_supported(strategy: str) -> None:
    """Refuse an unsupported strategy loudly, at startup.

    `limits` would otherwise raise deep inside the first rate-limited request,
    or — worse for the moving-window case — a future version could silently
    degrade. A limiter that stops limiting without saying so is precisely the
    defect class this module was written to remove.
    """
    if strategy not in SUPPORTED_STRATEGIES:
        raise RuntimeError(
            f"Rate-limit strategy {strategy!r} is not supported by the Postgres "
            f"storage backend (supported: {sorted(SUPPORTED_STRATEGIES)}). "
            "moving-window needs one row per request against the clinical "
            "database; use fixed-window, or provision Redis."
        )
