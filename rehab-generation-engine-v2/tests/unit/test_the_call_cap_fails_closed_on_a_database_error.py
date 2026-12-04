"""The C2 cap of six calls fails closed when the database fails (review M1).

The cap counts ledger rows. A failed read of the prior calls counted 0, and a
failed write-ahead insert dispatched the call with no row: a later claim in
the same episode under-counted, and nothing could reconcile the spend. Both now
wait out an outage and then raise, so the job ends DATABASE_UNAVAILABLE, which
a retry admits.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app.core import db_retry
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.infrastructure import job_repo
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.jobs import worker
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.fixture_schema import create_tables

_JOB = "m1-cap-fails-closed-0000000000000001"


def _outage() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("server closed the connection"))


@pytest.fixture(autouse=True)
def _fast_and_isolated(monkeypatch):
    from app.db.database import engine
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, [PlanGenerationCall.__table__])
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0.0, 0.0))
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield
    call_ledger._CONTEXT.set(None)


def _failing(times: int, then):
    """Raise an outage `times` times, then answer with `then`."""
    left = [times]

    def call(*args, **kwargs):
        if left[0] > 0:
            left[0] -= 1
            raise _outage()
        return then(*args, **kwargs)

    return call


class _Inner:
    def __init__(self):
        self.dispatched = 0

    async def call_with_tool(self, request):
        self.dispatched += 1
        return SimpleNamespace(tool_input={"ok": True})


def _rows() -> int:
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    with SessionLocal() as db:
        return db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).count()


def _dispatch(inner):
    spend_ledger.begin()
    call_ledger.begin(_JOB, 1)
    request = SimpleNamespace(generation_stage="assess_patient_context")
    return asyncio.run(RecordingLLMProvider(inner, record_artifacts=False).call_with_tool(request))


def test_a_ledger_insert_that_never_lands_dispatches_nothing(monkeypatch):
    monkeypatch.setattr(job_repo, "claim_is_current", _failing(99, lambda db, **kw: True))
    inner = _Inner()

    with pytest.raises(OperationalError):
        _dispatch(inner)
    assert inner.dispatched == 0, "a call went out with no ledger row"
    assert _rows() == 0


def test_a_ledger_insert_waits_out_a_blip_and_then_dispatches_with_its_row(monkeypatch):
    monkeypatch.setattr(job_repo, "claim_is_current", _failing(1, lambda db, **kw: True))
    inner = _Inner()

    _dispatch(inner)
    assert inner.dispatched == 1
    assert _rows() == 1, "the call went out before its ledger row existed"


def _count_db(count: int, outages: int):
    """A session whose call-row read fails `outages` times, then answers `count`
    settled rows. The prior-call count reads the rows themselves, so the one
    possibly-sent predicate decides each (call_ledger.possibly_sent, 070636b)."""
    rows = [SimpleNamespace(outcome="completed", attempt_no=1, reservation_token="t",
                            provider_observation_json=None) for _ in range(count)]
    answer = _failing(outages, lambda: rows)
    query = SimpleNamespace(filter=lambda *a: SimpleNamespace(all=answer))
    return SimpleNamespace(query=lambda *a: query, rollback=lambda: None)


def test_prior_calls_are_counted_through_a_blip(monkeypatch):
    monkeypatch.setattr(
        "app.features.plan_generation.application.generation_condition.episode_call_floors",
        lambda db, job_id: [0],
    )
    # The job never waited for the AI service: its attempt chain starts at 0.
    monkeypatch.setattr(
        "app.features.plan_generation.jobs.ai_service_wait.latest_wait_floor",
        lambda db, job_id: 0,
    )
    assert asyncio.run(worker._prior_physical_calls(_count_db(4, outages=1), _JOB)) == 4


def test_prior_calls_that_cannot_be_read_stop_the_run_instead_of_counting_zero(monkeypatch):
    monkeypatch.setattr(
        "app.features.plan_generation.application.generation_condition.episode_call_floors",
        lambda db, job_id: [0],
    )
    # The job never waited for the AI service: its attempt chain starts at 0.
    monkeypatch.setattr(
        "app.features.plan_generation.jobs.ai_service_wait.latest_wait_floor",
        lambda db, job_id: 0,
    )
    with pytest.raises(OperationalError):
        asyncio.run(worker._prior_physical_calls(_count_db(4, outages=99), _JOB))
