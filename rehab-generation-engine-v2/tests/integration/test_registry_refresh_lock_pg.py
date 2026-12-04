"""PG gate: the registry-refresh lock holder is read from the real catalogue (server gate only).

The hermetic tests (tests/unit/test_registry_refresh_lock_is_never_silently_held.py) stub
`_lock_holder`. This proves on PostgreSQL that the bigint key splits into pg_locks.classid/objid as
the query assumes, that a live flight reads as `peer_refreshing`, that a released lock has no
holder, and that a session which kept the lock and moved on reads as a leak.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

_PG = "postgresql" in (os.environ.get("DATABASE_URL") or "")
pytestmark = pytest.mark.skipif(not _PG, reason="PG gate: pg_locks/pg_stat_activity are PostgreSQL's")


def test_a_live_flight_is_read_as_a_peer_and_a_released_one_has_no_holder():
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m

    first = m._SingleFlight().__enter__()
    try:
        assert first.acquired
        second = m._SingleFlight().__enter__()
        try:
            assert not second.acquired, "one flight at a time"
        finally:
            second.__exit__(None, None, None)
        holder = m._lock_holder()
        assert holder is not None and "pg_try_advisory_lock" in holder["query"].lower()
        assert m._classify_holder(holder) == ("peer_refreshing", None)
    finally:
        first.__exit__(None, None, None)
    assert m._lock_holder() is None


def test_a_session_that_kept_the_lock_and_moved_on_reads_as_a_leak():
    from app.db.database import engine
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m

    with engine.connect() as conn:
        assert conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": m._ADVISORY_KEY}).scalar()
        try:
            conn.execute(text("SELECT 1"))  # the pooled session is reused for other work
            conn.commit()
            assert m._classify_holder(m._lock_holder()) == ("lock_leaked", "refresh_lock_leaked")
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": m._ADVISORY_KEY})
            conn.commit()


def test_a_flight_lost_before_its_release_does_not_keep_the_lock():
    """NEW-4 (staging 2026-10-11, E-31): the refresh lock was held since the 2026-10-10 boot by an
    idle pooled `myrehab_app` session, and every pass in every process skipped; vectors stayed at
    2026-10-06. A session-level advisory lock on a POOLED connection outlives a flight whose release
    never ran (a cancelled pass, a thread finishing after its awaiter is gone, a lost reference): the
    connection goes back to the pool with the lock. The flight's session must die with the flight.
    """
    import gc

    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m

    lost = m._SingleFlight().__enter__()
    assert lost.acquired
    del lost  # its __exit__ never runs
    gc.collect()
    retry = m._SingleFlight().__enter__()
    try:
        assert retry.acquired, f"a lost flight still holds the refresh lock: {m._lock_holder()}"
    finally:
        retry.__exit__(None, None, None)
    assert m._lock_holder() is None
