"""A persisted deadline wakes settlement before the ordinary idle poll."""
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.jobs import worker
from app.models.plan_generation_job import PlanGenerationJob
from app.features.plan_generation.application import dispatch_budget


@pytest.mark.asyncio
async def test_idle_wait_uses_next_submission_deadline(monkeypatch):
    monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", 100.125, raising=False)
    monkeypatch.setattr(worker, "_clock", lambda: 100.0)
    timeouts = []

    async def wait_for(awaitable, *, timeout):
        awaitable.close()
        timeouts.append(timeout)
        raise TimeoutError

    monkeypatch.setattr(worker.asyncio, "wait_for", wait_for)
    await worker._idle_wait()
    assert timeouts == [.125], "fixed five-second poll delays terminal status beyond stored deadline"


def test_poll_recovers_near_deadline_from_database_after_restart(factory, monkeypatch):
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(PlanGenerationJob(id="near-deadline", doctor_id=7, clinic_id=11,
            request_hash="near", request_payload={}, status="queued",
            created_at=now, generation_deadline_at=now+timedelta(seconds=2)))
        db.commit()
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", None, raising=False)
    monkeypatch.setattr(worker, "_clock", lambda: 100.0)
    worker._queued_jobs()
    assert 100 < worker._NEXT_EXPIRY_POLL <= 102


@pytest.mark.asyncio
@pytest.mark.parametrize("deadline,expected", [(None,5.0),(200.0,5.0),(99.0,0.0)])
async def test_empty_or_distant_queue_keeps_idle_interval(monkeypatch, deadline, expected):
    monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", deadline, raising=False)
    monkeypatch.setattr(worker, "_clock", lambda: 100.0)
    timeouts = []

    async def wait_for(awaitable, *, timeout):
        awaitable.close()
        timeouts.append(timeout)
        raise TimeoutError

    monkeypatch.setattr(worker.asyncio, "wait_for", wait_for)
    await worker._idle_wait()
    assert timeouts == [expected]


@pytest.mark.parametrize("legacy", [False, True])
def test_deadline_recovery_does_not_decrypt_clinical_payload(factory, monkeypatch, legacy):
    from sqlalchemy import event
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(PlanGenerationJob(id="timestamp-only", doctor_id=7, clinic_id=11,
            request_hash="timestamp", request_payload={"case_history_text":"must not be loaded"}, status="running",
            created_at=now-timedelta(seconds=dispatch_budget.GENERATION_DEADLINE_SECONDS-2) if legacy else now,
            generation_deadline_at=None if legacy else now+timedelta(seconds=2)))
        db.commit()
        statements = []
        def record(conn,cursor,statement,parameters,context,many):
            statements.append(statement)
        event.listen(db.get_bind(), "before_cursor_execute", record)
        try:
            monkeypatch.setattr(worker, "_clock", lambda: 100.0)
            monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", None)
            worker._remember_next_expiry_poll(db)
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", record)
        assert 100 < worker._NEXT_EXPIRY_POLL <= 102
        assert len(statements) == 1
        assert all(name not in statements[0] for name in ("request_payload", "result_json", "checkpoint"))


def test_already_expired_locked_candidate_does_not_create_zero_delay_poll_loop(factory, monkeypatch):
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(PlanGenerationJob(id="expired-locked", doctor_id=7, clinic_id=11,
            request_hash="expired-locked", request_payload={}, status="running",
            created_at=now-timedelta(seconds=300), generation_deadline_at=now-timedelta(seconds=1)))
        db.commit()
        monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", 1.0)
        worker._remember_next_expiry_poll(db)
        assert worker._NEXT_EXPIRY_POLL is None


@pytest.mark.asyncio
async def test_virtual_clock_settles_at_immutable_deadline_without_paid_dispatch(factory, monkeypatch):
    from app.features.plan_generation.infrastructure import job_deadline
    wall = datetime.now(timezone.utc)
    original_deadline = wall + timedelta(seconds=.125)
    state = {"wall": wall, "monotonic":100.0}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state["wall"]

    with factory() as db:
        db.add(PlanGenerationJob(id="virtual-expiry", doctor_id=7, clinic_id=11,
            request_hash="virtual", request_payload={}, status="queued",
            created_at=wall, generation_deadline_at=original_deadline))
        db.commit()
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "datetime", Clock)
    monkeypatch.setattr(job_deadline, "datetime", Clock)
    monkeypatch.setattr(worker, "_clock", lambda: state["monotonic"])
    monkeypatch.setattr(worker, "_NEXT_EXPIRY_POLL", None)

    async def advance(awaitable, *, timeout):
        awaitable.close()
        state["wall"] += timedelta(seconds=timeout)
        state["monotonic"] += timeout
        raise TimeoutError

    monkeypatch.setattr(worker.asyncio, "wait_for", advance)
    worker._queued_jobs()
    await worker._idle_wait()
    assert worker._queued_jobs() == []
    with factory() as db:
        row = db.get(PlanGenerationJob,"virtual-expiry")
        assert row.status == "failed" and row.error_code == "GENERATION_DEADLINE_EXPIRED"
        assert job_deadline.utc(row.completed_at) == original_deadline
        assert job_deadline.utc(row.generation_deadline_at) == original_deadline
        assert row.attempt_count == 0 and row.result_json is None
