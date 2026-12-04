"""The guard's counts must be CLUSTER-wide, not per-process.

THE DEFECT THIS PINS — REPRODUCED ON PRODUCTION
-----------------------------------------------
The counters lived in per-process memory and this app runs FOUR instances behind
a load balancer, so a `/health` read reported only whichever instance the
balancer picked. Six consecutive reads of the SAME traffic, 2026-07-27:

    observed = 0, 2, 4, 2, 2, 2

That is the detector failing in exactly the way it exists to prevent: it can
report `ok: true` while another instance is serving an unguarded query. A
self-report that sees a quarter of the fleet is not a self-report.

Instances now buffer in memory and flush into `assignment_guard_stats` from
their own `/health` — never from the cursor event, because writing to the
database inside the listener that observes database writes would be re-entrant.
"""

from __future__ import annotations

import inspect

import pytest
from sqlalchemy import text

from app.core import assignment_guard as ag

UNGUARDED = (
    "SELECT doctor_patient.id FROM doctor_patient "
    "WHERE doctor_patient.doctor_id = %(d)s AND doctor_patient.status = 'active'"
)
GUARDED = (
    "SELECT doctor_patient.id FROM doctor_patient "
    "WHERE doctor_patient.status = 'active' "
    "AND doctor_patient.episode_ended_at IS NULL"
)


def setup_function() -> None:
    ag.reset()


# ── the mechanism, without a database ───────────────────────────────────────


def test_drain_returns_and_clears_in_one_step():
    """Returning and clearing must be atomic, or a concurrent flush
    double-counts what it just took."""
    ag.observe(GUARDED)
    ag.observe(UNGUARDED)
    first = ag.drain()
    assert (first["guarded"], first["unguarded"]) == (1, 1)
    assert ag.snapshot()["observed"] == 0, "drain must leave the buffer empty"
    second = ag.drain()
    assert (second["guarded"], second["unguarded"]) == (0, 0)


def test_a_failed_flush_restores_the_buffer_and_says_so():
    """Losing counts on a transient DB error would silently under-report, and
    an instance-scoped reading must never be mistaken for a fleet all-clear."""

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("table missing")

        def rollback(self):
            pass

    ag.observe(UNGUARDED)
    out = ag.flush_and_read(_Broken())
    assert out["scope"] == "instance", "a degraded reading must declare its scope"
    assert ag.snapshot()["unguarded"] == 1, "the buffer must be restored, not lost"


def test_the_flush_is_not_called_from_the_cursor_event():
    """Writing to the database from the listener that observes database writes
    is re-entrant. The flush belongs to /health."""
    src = inspect.getsource(ag.install)
    assert "flush_and_read" not in src
    assert "observe(statement, parameters)" in src


def test_health_reports_the_scope_of_the_reading():
    from app import main

    src = inspect.getsource(main._assignment_guard_snapshot)
    assert '"instance"' in src and "flush_and_read" in src


# ── the real thing, against a real database ─────────────────────────────────


@pytest.fixture()
def pg(request):
    """A live Postgres session, or skip. This is the only way to prove the
    cross-instance merge — sqlite has no JSONB or ON CONFLICT DO UPDATE here."""
    import os

    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or "postgres" not in url:
        pytest.skip("cluster merge needs a real Postgres; set TEST_DATABASE_URL")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    eng = create_engine(url)
    s = sessionmaker(bind=eng)()
    try:
        s.execute(text("SELECT 1 FROM assignment_guard_stats LIMIT 1"))
        s.commit()
    except Exception:
        s.rollback()
        pytest.skip("assignment_guard_stats not migrated in this database")
    yield s
    s.close()


def test_two_instances_accumulate_into_one_shared_total(pg):
    """THE ASSERTION THAT MATTERS: instance B's read includes instance A's counts."""
    before = pg.execute(
        text("SELECT observed, guarded, unguarded FROM assignment_guard_stats WHERE id = 1")
    ).first()
    base = int(before[0]) if before else 0

    ag.reset()
    ag.observe(GUARDED)
    ag.observe(GUARDED)
    a = ag.flush_and_read(pg)  # "instance A"

    ag.reset()
    ag.observe(GUARDED)
    b = ag.flush_and_read(pg)  # "instance B", separate buffer

    assert a["scope"] == b["scope"] == "cluster"
    assert b["observed"] == base + 3, (
        f"instance B read {b['observed']}, expected the cluster total {base + 3}; "
        "the counters are still per-process"
    )
    assert b["observed"] > a["observed"], "the second flush must accumulate, not replace"
