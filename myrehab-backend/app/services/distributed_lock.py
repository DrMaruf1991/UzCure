"""
Distributed Lock Service — Postgres Advisory Locks
====================================================
Replaces asyncio.Lock for multi-worker plan generation deduplication.

Why Postgres advisory locks:
  - Works across all workers/pods (shared DB)
  - No new infrastructure (no Redis dependency)
  - Automatically released on connection close (crash-safe)
  - Non-blocking try_lock + blocking wait_lock options
  - Zero cost when not contended

Usage:
    async with DistributedLock(db, "plan_gen", idem_key, timeout=180):
        # Only one worker runs this block for the given key

Evidence: PostgreSQL docs §13.3.5 Advisory Locks
"""

import hashlib
import logging
import asyncio
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# ============================================================================
# ADVISORY LOCK KEY GENERATION
# ============================================================================


def _make_lock_id(namespace: str, key: str) -> int:
    """Convert string key to int64 for pg_advisory_lock.

    Postgres advisory locks require a bigint key.
    We hash the namespace+key to a stable 63-bit integer (positive).
    """
    combined = f"{namespace}:{key}"
    digest = hashlib.sha256(combined.encode()).hexdigest()
    # Take first 15 hex chars (60 bits) → fits in int64, always positive
    return int(digest[:15], 16)


# ============================================================================
# DISTRIBUTED LOCK
# ============================================================================


class DistributedLock:
    """Postgres advisory lock for cross-worker mutual exclusion.

    Args:
        db: SQLAlchemy session (must be from the same connection pool)
        namespace: Lock category (e.g., "plan_gen", "embedding")
        key: Unique identifier within namespace (e.g., idempotency key)
        timeout: Max seconds to wait for lock (0 = non-blocking)

    Usage as async context manager:
        async with DistributedLock(db, "plan_gen", idem_key, timeout=180):
            # critical section — only one worker at a time

    Behavior:
        - try_lock: Non-blocking attempt, returns immediately
        - wait_lock: Blocks up to timeout seconds, raises on timeout
        - Auto-releases on exit (session-level lock)
        - Crash-safe: released when DB connection drops
    """

    def __init__(
        self, db: Session, namespace: str, key: str, timeout: int = 580
    ):  # Must exceed max outer timeout (570s)
        self.db = db
        self.namespace = namespace
        self.key = key
        self.timeout = timeout
        self.lock_id = _make_lock_id(namespace, key)
        self.acquired = False
        # BUG-ADVISORY-LOCK (2026-04-22): pinned connection — see try_lock.
        self._conn = None

    def try_lock(self) -> bool:
        """Non-blocking lock attempt. Returns True if acquired.

        BUG-ADVISORY-LOCK (2026-04-22, root-caused 2026-07): Postgres advisory
        locks are *connection-scoped* — held until explicitly unlocked or the
        backend connection physically closes, NOT transaction-scoped. Tying the
        lock to the caller's SQLAlchemy Session is fragile: on commit/close that
        session returns its pooled connection (still holding the lock) to the
        pool, and a later ``pg_advisory_unlock`` on a different checkout is a
        silent no-op (the lock leaks, wedging the single-writer section). This
        was verified against real Postgres — see
        tests/services/test_distributed_lock_pg.py.

        Fix: this lock checks out its OWN dedicated connection straight from the
        engine and runs BOTH the acquire and the release on it. Ownership is now
        fully independent of ``db``'s transaction lifecycle — the caller may
        commit or close its own session freely and can never leak this lock.
        """
        try:
            # Pin a DEDICATED connection (from the engine, not `db`'s session) for
            # the lock's lifetime, so commit/close on `db` cannot touch it.
            if self._conn is None:
                self._conn = self.db.get_bind().connect()
            result = self._conn.execute(
                text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": self.lock_id}
            )
            self.acquired = bool(result.scalar())
            if self.acquired:
                logger.debug(
                    f"[DistLock] Acquired: {self.namespace}:{self.key[:12]} (id={self.lock_id})"
                )
            return self.acquired
        except Exception as e:
            logger.warning(f"[DistLock] try_lock failed: {e}")
            # Could not even run the lock query (e.g. a non-Postgres backend):
            # drop the connection we opened so it is not leaked.
            self._drop_conn()
            return False

    async def wait_lock(self) -> bool:
        """Blocking lock with timeout. Polls every 0.5s.

        Returns True if acquired within timeout, False otherwise.
        Uses pg_try_advisory_lock in a polling loop (non-blocking to asyncio).
        """
        elapsed = 0.0
        interval = 0.5  # Poll every 500ms

        while elapsed < self.timeout:
            if self.try_lock():
                return True
            await asyncio.sleep(interval)
            elapsed += interval

        logger.warning(
            f"[DistLock] Timeout after {self.timeout}s: {self.namespace}:{self.key[:12]}"
        )
        return False

    def release(self):
        """Release the advisory lock, then return the dedicated connection.

        The unlock runs on the SAME connection that acquired the lock (this lock
        owns it, independent of ``db``), so it always targets the right backend
        — it cannot silently no-op because the caller committed or closed its
        own session. See ``try_lock`` for the rationale.
        """
        if self._conn is not None:
            try:
                if self.acquired:
                    self._conn.execute(
                        text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": self.lock_id}
                    )
                    logger.debug(f"[DistLock] Released: {self.namespace}:{self.key[:12]}")
            except Exception as e:
                logger.warning(f"[DistLock] Release failed: {e}")
            finally:
                self.acquired = False
                self._drop_conn()

    def _drop_conn(self):
        """Return the dedicated connection to the pool (the unlock, if any, has
        already run on it) and clear the reference. Safe to call repeatedly."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    async def __aenter__(self):
        acquired = await self.wait_lock()
        if not acquired:
            raise TimeoutError(
                f"Could not acquire distributed lock for {self.namespace}:{self.key[:12]} "
                f"within {self.timeout}s"
            )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self.release()
        return False  # Don't suppress exceptions


# ============================================================================
# CONVENIENCE FUNCTIONS
# ============================================================================


def try_distributed_lock(db: Session, namespace: str, key: str) -> Optional["DistributedLock"]:
    """Try to acquire lock without waiting. Returns lock object or None.

    Caller MUST call lock.release() when done.
    """
    lock = DistributedLock(db, namespace, key, timeout=0)
    if lock.try_lock():
        return lock
    return None


def check_lock_status(db: Session, namespace: str, key: str) -> bool:
    """Check if a lock is currently held (without acquiring it).

    BUG-ADVISORY-LOCK (2026-04-22): the acquire and release statements must
    run on the same Postgres backend connection. See DistributedLock.try_lock.
    """
    lock_id = _make_lock_id(namespace, key)
    try:
        conn = db.connection()
        result = conn.execute(text("SELECT pg_try_advisory_lock(:lid)"), {"lid": lock_id})
        acquired = bool(result.scalar())
        if acquired:
            # We got it — means it was free. Release immediately on the same connection.
            conn.execute(text("SELECT pg_advisory_unlock(:lid)"), {"lid": lock_id})
            return False  # Lock was NOT held
        return True  # Lock IS held by someone else
    except Exception:
        return False


# ============================================================================
# OBSERVABILITY
# ============================================================================


def get_active_locks(db: Session) -> list:
    """List all advisory locks held by this database.

    Useful for admin debugging.
    """
    try:
        result = db.execute(
            text("""
            SELECT classid, objid, mode, granted, pid
            FROM pg_locks
            WHERE locktype = 'advisory'
            ORDER BY pid
        """)
        )
        return [
            {
                "classid": row.classid,
                "objid": row.objid,
                "mode": row.mode,
                "granted": row.granted,
                "pid": row.pid,
            }
            for row in result
        ]
    except Exception as e:
        logger.warning(f"[DistLock] Could not query active locks: {e}")
        return []
