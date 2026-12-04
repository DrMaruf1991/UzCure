"""Real-Postgres behavior contract for DistributedLock (advisory locks don't
exist in SQLite, so these are gated on a Postgres TEST_DATABASE_URL).

These pin the root-cause fix: the lock owns its OWN engine connection, so its
ownership is independent of the caller's Session — a caller may commit or close
its own session without ever leaking the lock. Before the fix, committing on the
lock's session made release() a silent no-op and the lock leaked (verified: this
file's test_release_survives_commit_on_caller_session fails on the old code).
"""

import os

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.services.distributed_lock import DistributedLock, _make_lock_id

pytestmark = pytest.mark.skipif(
    "postgresql" not in (os.environ.get("TEST_DATABASE_URL") or ""),
    reason="advisory locks require a real Postgres TEST_DATABASE_URL",
)


def _holders(lock_id):
    s = SessionLocal()
    try:
        return s.execute(
            text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND objid=:o"),
            {"o": lock_id & 0xFFFFFFFF},
        ).scalar()
    finally:
        s.close()


def test_mutual_exclusion():
    sA, sB = SessionLocal(), SessionLocal()
    try:
        a = DistributedLock(sA, "dltest", "excl", timeout=0)
        b = DistributedLock(sB, "dltest", "excl", timeout=0)
        assert a.try_lock() is True
        assert b.try_lock() is False
        a.release()
        assert b.try_lock() is True
        b.release()
    finally:
        sA.close()
        sB.close()


def test_release_frees_the_lock():
    lid = _make_lock_id("dltest", "free")
    s = SessionLocal()
    try:
        lk = DistributedLock(s, "dltest", "free", timeout=0)
        assert lk.try_lock() is True
        assert _holders(lid) == 1
        lk.release()
        assert _holders(lid) == 0, "release() must free the advisory lock"
    finally:
        s.close()


def test_release_survives_commit_on_caller_session():
    """Root-cause fix: the caller committing its own session must NOT leak the lock.

    Old code (lock on db's pooled connection): commit swapped the connection, so
    release() unlocked the wrong backend and the lock leaked. Now the lock owns a
    dedicated connection, so release() always frees it.
    """
    lid = _make_lock_id("dltest", "commit")
    s = SessionLocal()
    try:
        lk = DistributedLock(s, "dltest", "commit", timeout=0)
        assert lk.try_lock() is True
        s.commit()            # caller commits on its own session (previously fatal)
        s.execute(text("SELECT 1"))  # force a fresh transaction/connection on `s`
        lk.release()
        assert _holders(lid) == 0, "lock leaked after the caller committed its session"
    finally:
        s.close()


def test_release_is_idempotent():
    s = SessionLocal()
    try:
        lk = DistributedLock(s, "dltest", "idem", timeout=0)
        assert lk.try_lock() is True
        lk.release()
        lk.release()  # must not raise
    finally:
        s.close()
