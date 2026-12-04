"""Boot seeding must be serialised across app instances.

WHY THIS FILE EXISTS
--------------------
`start.sh` runs `python -m app.seeds.run_all` on EVERY instance, and it runs
AFTER alembic's advisory lock (`alembic/env.py`, id 778801) has been released.

At one instance that was harmless, which is why it was never a problem. Scaling
to two instances makes two containers seed the same tables at the same moment,
and only 2 of the 7 seed modules check for existing rows — so the rest can
duplicate clinical reference data.

The lock uses the pattern already proven in this repo (migrations: 778801,
scheduler: 81810061). Verified against a real Postgres 2026-07-26: a second
holder blocks, proceeds once the lock frees, and the lock auto-releases when the
holder's connection drops, so a crashed seeder cannot deadlock a boot.

Two properties are pinned here because getting either wrong is silent:
  * required reference seeding must not run after coordination failed,
  * the context releases the lock when the seed body raises. The orchestrator
    returns its failure flag; the entry point owns the process exit status.
"""

from __future__ import annotations

import inspect

import pytest

from app.seeds import run_all


def test_the_seed_lock_id_is_distinct_from_the_other_boot_locks():
    """Sharing an id with migrations would deadlock boot against itself."""
    assert run_all._SEED_LOCK_ID == 778802
    assert run_all._SEED_LOCK_ID != 778801, "must not collide with the alembic migration lock"
    assert run_all._SEED_LOCK_ID != 81810061, "must not collide with the scheduler lock"


def test_the_entry_point_seeds_inside_the_lock():
    """A lock nothing calls is not a lock."""
    src = inspect.getsource(run_all)
    main = src.split('if __name__ == "__main__":')[1]
    assert "with _seed_lock():" in main
    assert "_run_all_seeds()" in main


def test_the_orchestrator_returns_instead_of_exiting():
    """The caller owns the process exit; the orchestrator returns its status."""
    body = inspect.getsource(run_all._run_all_seeds)
    assert not any(line.strip().startswith("sys.exit(") for line in body.splitlines())
    # The contract: it returns a bool.
    assert body.rstrip().endswith("return failed")
    assert run_all._run_all_seeds.__annotations__.get("return") is bool


@pytest.mark.parametrize("failure_at", ["connect", "acquire"])
def test_a_lock_failure_refuses_uncoordinated_seeding(monkeypatch, failure_at):
    from types import SimpleNamespace
    import app.db.database as db

    closed, entered = [], []
    class Connection:
        def exec_driver_sql(self, sql):
            if "pg_advisory_lock" in sql:
                raise RuntimeError("synthetic lock acquisition failure")
        def close(self):
            closed.append(True)
    def connect():
        if failure_at == "connect":
            raise RuntimeError("synthetic connection failure")
        return Connection()
    monkeypatch.setattr(db, "engine", SimpleNamespace(connect=connect))
    with pytest.raises(RuntimeError, match="synthetic"):
        with run_all._seed_lock():
            entered.append(True)
    assert entered == []
    assert closed == ([True] if failure_at == "acquire" else [])


def test_the_lock_is_released_even_when_seeding_raises(monkeypatch):
    """A crashing seeder must not leave the lock held for the next boot."""
    released = {"unlock": False, "closed": False}

    class _Conn:
        def exec_driver_sql(self, sql):
            if "pg_advisory_unlock" in sql:
                released["unlock"] = True

        def close(self):
            released["closed"] = True

    class _Engine:
        def connect(self):
            return _Conn()

    import app.db.database as db

    monkeypatch.setattr(db, "engine", _Engine(), raising=False)

    try:
        with run_all._seed_lock():
            raise ValueError("seeder blew up")
    except ValueError:
        pass

    assert released["unlock"] is True, "the lock must be released on the failure path"
    assert released["closed"] is True
