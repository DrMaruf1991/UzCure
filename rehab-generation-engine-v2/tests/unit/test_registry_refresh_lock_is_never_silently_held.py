"""The registry-embedding single-flight lock is released on every path, and a held lock is explained.

Silent-root hunt, 2026-10-09 (staging e6fb709, read-only). Two gunicorn workers each run
`_registry_embedding_loop` on the same timer; the loser of each race logged INFO
"registry_embedding_refresh_skipped another process holds the refresh" and returned this process's
last condition unchanged. Live, that was benign (both workers' /health showed state=current,
2461/2461 vectors, observed 16:31Z). The same code, unchanged in the candidate, had three silent
holes found by reading it:

  1. A pass cancelled (wait_for timeout, shutdown) while `_SingleFlight.__enter__` runs in its
     thread loses the flight: the thread still takes the session-level advisory lock, nothing ever
     calls `__exit__`, and the connection goes back to the pool with the lock held. From then on
     every pass in every process "skips" forever.
  2. The skip path could not tell a peer's live pass from a leaked or stuck lock, so both read as
     the same INFO line and no operator was told.
  3. The condition on /health carried no age, so a process that kept skipping kept presenting its
     last observation as the current one.

Offline only: the flight and the lock-holder read are doubles; the PostgreSQL read itself is
proved by tests/integration/test_registry_refresh_lock_pg.py on the server PG gate.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.infrastructure import embedding_provider
from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m


class _Provider:
    model = "text-embedding-3-small"
    is_fixture = True


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(m, "_LOCAL_LOCK", None)
    monkeypatch.setattr(embedding_provider, "build_embedding_provider", lambda: _Provider())
    saved = dict(m._CONDITION)
    m._CONDITION.clear()
    m._CONDITION.update({"state": "current", "rows": 3, "rows_with_current_vector": 3,
                         "observed_at": datetime.now(timezone.utc).isoformat()})
    yield
    m._CONDITION.clear()
    m._CONDITION.update(saved)


class _LostRace:
    acquired = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None


async def test_a_pass_cancelled_while_taking_the_lock_still_releases_it(monkeypatch):
    entered, proceed, released = threading.Event(), threading.Event(), threading.Event()

    class SlowFlight:
        acquired = False

        def __enter__(self):
            entered.set()
            proceed.wait(5)
            self.acquired = True  # the lock is now held on this flight's session
            return self

        def __exit__(self, *exc):
            released.set()

    monkeypatch.setattr(m, "_SingleFlight", SlowFlight)
    task = asyncio.create_task(m.run_registry_embedding_maintenance())
    assert await asyncio.to_thread(entered.wait, 5)
    task.cancel()  # the worker's wait_for timeout, or shutdown, lands mid-acquire
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.to_thread(released.wait, 5), (
        "a flight that took the lock after its pass was cancelled was never released: the "
        "session-level lock would stay on a pooled connection and every later pass would skip"
    )


async def test_a_peer_refreshing_now_is_recorded_with_who_and_how_long_and_no_alert(monkeypatch, caplog):
    monkeypatch.setattr(m, "_SingleFlight", _LostRace)
    monkeypatch.setattr(m, "_lock_holder", lambda: {
        "pid": 4242, "client_addr": "172.20.0.4", "state": "idle in transaction",
        "query": "SELECT pg_try_advisory_lock(491360972130)", "held_seconds": 3.0,
    })
    with caplog.at_level(logging.INFO):
        out = await m.run_registry_embedding_maintenance()
    assert out["state"] == "current", "a peer's live pass does not degrade this process's coverage"
    attempt = out["last_attempt"]
    assert attempt["outcome"] == "peer_refreshing"
    assert attempt["holder"]["pid"] == 4242 and attempt["holder"]["held_seconds"] == 3.0
    assert "REGISTRY_SEMANTIC_SEARCH_DEGRADED" not in caplog.text
    assert m.registry_retrieval_condition()["last_attempt"]["outcome"] == "peer_refreshing"


async def test_a_lock_held_past_the_pass_budget_is_degraded_and_alerted(monkeypatch, caplog):
    monkeypatch.setattr(m, "_SingleFlight", _LostRace)
    monkeypatch.setattr(m, "_lock_holder", lambda: {
        "pid": 4242, "client_addr": "172.20.0.4", "state": "idle in transaction",
        "query": "SELECT pg_try_advisory_lock(491360972130)",
        "held_seconds": m.PASS_BUDGET_SECONDS + m.LOCK_GRACE_SECONDS + 1,
    })
    with caplog.at_level(logging.INFO):
        out = await m.run_registry_embedding_maintenance()
    assert out["state"] == "degraded" and out["reason"] == "refresh_lock_held_past_pass_budget"
    assert "REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text
    assert "another process holds the refresh" not in caplog.text


async def test_a_lock_whose_session_moved_on_is_a_leak_degraded_and_alerted(monkeypatch, caplog):
    monkeypatch.setattr(m, "_SingleFlight", _LostRace)
    # The flight's session runs nothing between lock and unlock. A holder whose last statement is
    # anything else is a pooled connection that kept the lock after its flight was lost.
    monkeypatch.setattr(m, "_lock_holder", lambda: {
        "pid": 4243, "client_addr": "172.20.0.4", "state": "idle",
        "query": "SELECT exercise_library.exercise_id FROM exercise_library", "held_seconds": 1.0,
    })
    with caplog.at_level(logging.INFO):
        out = await m.run_registry_embedding_maintenance()
    assert out["state"] == "degraded" and out["reason"] == "refresh_lock_leaked"
    assert "REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text


async def test_an_unreadable_holder_is_named_not_guessed(monkeypatch, caplog):
    monkeypatch.setattr(m, "_SingleFlight", _LostRace)

    def refuse():
        raise RuntimeError("catalog read refused")

    monkeypatch.setattr(m, "_lock_holder", refuse)
    with caplog.at_level(logging.INFO):
        out = await m.run_registry_embedding_maintenance()
    assert out["state"] == "current"
    assert out["last_attempt"]["outcome"] == "holder_unreadable:RuntimeError"
    assert "registry_embedding_refresh_deferred" in caplog.text


def test_the_classification_never_calls_a_privilege_masked_holder_a_leak():
    masked = {"pid": 1, "client_addr": None, "state": None, "query": "<insufficient privilege>",
              "held_seconds": None}
    assert m._classify_holder(masked) == ("holder_unreadable:insufficient_privilege", None)
    assert m._classify_holder(None) == ("peer_finished", None)


def test_the_lock_budget_covers_the_worker_pass_timeout():
    from app.features.plan_generation.jobs import worker

    assert worker._EMBEDDING_PASS_TIMEOUT_SECONDS <= m.PASS_BUDGET_SECONDS, (
        "a pass the worker still allows must not be reported as a stuck lock"
    )


def test_health_states_how_old_the_observation_is_and_flags_a_stale_one(monkeypatch):
    long_ago = datetime.now(timezone.utc) - timedelta(days=1)
    m._CONDITION["observed_at"] = long_ago.isoformat()
    condition = m.registry_retrieval_condition()
    assert condition["observation_age_seconds"] >= 86000
    assert condition["observation_stale"] is True
    m._CONDITION["observed_at"] = datetime.now(timezone.utc).isoformat()
    fresh = m.registry_retrieval_condition()
    assert fresh["observation_stale"] is False


def test_the_flight_session_is_never_returned_to_the_pool(monkeypatch):
    """NEW-4: the lock is session-level; a pooled session kept it after a flight whose release
    never ran (staging, held since the 2026-10-10 boot). The flight detaches its connection before
    it takes the lock, so the session ends with the flight (PG proof:
    tests/integration/test_registry_refresh_lock_pg.py::test_a_flight_lost_before_its_release_does_not_keep_the_lock)."""
    import app.db.database as database
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m

    steps: list[str] = []

    class _Conn:
        def detach(self):
            steps.append("detach")

        def execute(self, statement, params=None):
            steps.append(str(statement).split("(")[0])
            return type("R", (), {"scalar": lambda self: True})()

        def close(self):
            steps.append("close")

    class _Engine:
        dialect = type("D", (), {"name": "postgresql"})()

        def connect(self):
            return _Conn()

    monkeypatch.setattr(database, "engine", _Engine())
    flight = m._SingleFlight().__enter__()
    flight.__exit__(None, None, None)
    assert steps[:2] == ["detach", "SELECT pg_try_advisory_lock"], steps
    assert steps[-1] == "close"
