"""The startup coordinator's lock connection is not taken from the pool its stages use.

Measured on preview 2026-10-07: `python -m app.scripts.bootstrap` died at every boot with
"QueuePool limit of size 1 overflow 0 reached" and the API never started. The admin
engine's pool is budgeted for serving processes (DB_ADMIN_POOL_CONNECTIONS=1 when the
runtime role is separate; staging measured size 1, overflow 0 as well). main() held the
advisory lock on a connection checked out from that pool, then each stage opened its own
connection from the same pool and waited out pool_timeout.

This drives main() itself on PostgreSQL with that exact pool shape: every stage checks out
a connection from app.db.database.engine while the coordinator holds the lock.
"""
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import QueuePool

from app.db import database
from app.db.bootstrap_lock import BOOTSTRAP_LOCK_ID
from app.scripts import bootstrap as module

URL = os.getenv("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL.startswith("postgresql"), reason="PostgreSQL required")


def test_every_stage_gets_a_connection_while_main_holds_the_lock(monkeypatch):
    served = create_engine(URL, poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=2)
    monkeypatch.setattr(database, "engine", served)
    stages = []

    def stage(name, args):
        with served.connect() as connection:
            held = connection.execute(text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = :key AND granted"
            ), {"key": BOOTSTRAP_LOCK_ID}).scalar_one()
        stages.append((name, held))

    try:
        module.main(runner=stage, migrator=lambda connection: stage("alembic", ()))
    finally:
        served.dispose()
    assert [name for name, _ in stages][:2] == ["app.scripts.cleanup_duplicate_current_plans", "alembic"]
    assert len(stages) == 2 + len(module.REQUIRED_STEPS)
    assert all(held == 1 for _, held in stages), stages
    with served.connect() as connection:
        assert connection.execute(text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = :key"
        ), {"key": BOOTSTRAP_LOCK_ID}).scalar_one() == 0
    served.dispose()
