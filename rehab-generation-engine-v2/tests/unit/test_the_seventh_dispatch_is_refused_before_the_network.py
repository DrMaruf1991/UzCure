"""C2: a job makes at most THREE physical provider requests - ASSESS, AUTHOR,
VERIFY (owner, 2026-10-09; it was five, then six with a gap continuation). A
fourth is refused before a ledger row is written and before anything leaves the
process."""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import (
    MAX_PHYSICAL_CALLS_PER_JOB,
    PhysicalCallCapReached,
)
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from dataclasses import replace

from app.features.plan_generation.application.dispatch_budget import GENERATION_STAGES
from tests.unit.test_g0_call_ledger import _Provider, _req, _rows


def _stage(stage):
    return replace(_req(), generation_stage=stage)
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.fixture_schema import create_tables


@pytest.fixture(autouse=True)
def _schema(monkeypatch):
    from app.db.database import engine
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, [PlanGenerationCall.__table__])
    # P2-T4's lease fence (merged into this worktree's base after this test was
    # written) guards every ledger write with claim_is_current, which needs a
    # real plan_generation_jobs row. These tests are about the C2 physical-call
    # cap, not the fence, so bypass it the same way test_g0_call_ledger.py does;
    # the fence itself is tested in test_a_displaced_claim_writes_nothing.py.
    monkeypatch.setattr(job_repo, "claim_is_current", lambda db, **kw: True)
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield


@pytest.fixture(autouse=True)
def _fresh_ledger():
    # The ledger context is a ContextVar in this thread; leave none behind, or
    # a later test would inherit this job's exhausted cap.
    token = call_ledger._CONTEXT.set(None)
    yield
    call_ledger._CONTEXT.reset(token)


def test_the_cap_is_three():
    assert MAX_PHYSICAL_CALLS_PER_JOB == 3 == len(GENERATION_STAGES)


def test_the_fourth_dispatch_is_refused_before_the_network():
    job_id = "cap-0000000000000000000000000000004"
    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    for stage in GENERATION_STAGES:
        asyncio.run(provider.call_with_tool(_stage(stage)))
    with pytest.raises(PhysicalCallCapReached):
        asyncio.run(provider.call_with_tool(_stage(GENERATION_STAGES[0])))
    assert inner.calls == MAX_PHYSICAL_CALLS_PER_JOB
    assert len(_rows(job_id)) == MAX_PHYSICAL_CALLS_PER_JOB


def test_calls_an_earlier_claim_made_count_against_the_cap():
    job_id = "cap-0000000000000000000000000000002"
    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin(
        job_id,
        2,
        prior_physical_calls=MAX_PHYSICAL_CALLS_PER_JOB - 2,
        physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB,
    )
    asyncio.run(provider.call_with_tool(_stage(GENERATION_STAGES[1])))
    asyncio.run(provider.call_with_tool(_stage(GENERATION_STAGES[2])))
    with pytest.raises(PhysicalCallCapReached):
        asyncio.run(provider.call_with_tool(_stage(GENERATION_STAGES[0])))
    assert inner.calls == 2


def test_a_ledger_opened_without_an_explicit_cap_still_has_the_durable_call_limit():
    job_id = "cap-none"
    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    for stage in GENERATION_STAGES:
        asyncio.run(provider.call_with_tool(_stage(stage)))
    # Resetting the in-memory context and omitting the cap cannot reset durable spend.
    call_ledger.begin(job_id, 2)
    with pytest.raises(PhysicalCallCapReached):
        asyncio.run(provider.call_with_tool(_stage(GENERATION_STAGES[0])))
    assert inner.calls == MAX_PHYSICAL_CALLS_PER_JOB
    assert len(_rows(job_id)) == MAX_PHYSICAL_CALLS_PER_JOB


def test_the_refusal_is_not_a_physical_call():
    assert PhysicalCallCapReached.physical_call is False
    assert PhysicalCallCapReached.code == "PHYSICAL_CALL_CAP_REACHED"


def test_a_refusal_chained_over_a_503_still_reports_the_cap():
    """Two of the three retry mechanisms raise the refusal inside an `except`
    block for the failed 6th call, so its `__context__`/`__cause__` is a
    provider error. The cap's own code must win, not the provider's."""
    from app.features.plan_generation.application.technical_failure import (
        technical_failure_summary,
    )

    older = RuntimeError("fixture upstream 503")
    older.status_code = 503
    refusal = PhysicalCallCapReached("fixture cap")
    refusal.__context__ = older
    assert technical_failure_summary(refusal)["code"] == "PHYSICAL_CALL_CAP_REACHED"


def test_a_refusal_chained_over_a_429_still_reports_the_cap():
    from app.features.plan_generation.application.technical_failure import (
        technical_failure_summary,
    )

    older = RuntimeError("fixture rate limit")
    older.status_code = 429
    refusal = PhysicalCallCapReached("fixture cap")
    refusal.__context__ = older
    assert technical_failure_summary(refusal)["code"] == "PHYSICAL_CALL_CAP_REACHED"


def test_the_cap_code_is_not_transient():
    from app.services.generation_episode import FAILURE_TRANSIENT, class_for_code

    assert class_for_code("PHYSICAL_CALL_CAP_REACHED") != FAILURE_TRANSIENT
