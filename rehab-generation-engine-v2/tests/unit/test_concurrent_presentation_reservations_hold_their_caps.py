"""Concurrent presentation reservations never exceed their durable caps.

Chunked presentation sends a plan's translations concurrently. The recording leaf
counts and inserts a reservation under the job row's exclusive lock
(job_repo.claim_is_current(exclusive=True) -> SELECT ... FOR UPDATE), so a burst
larger than the cap reserves exactly the cap. The recording tests' stub of
claim_is_current drops that lock; here the real one runs against a claimed job row.

Reservations run on executor threads, so whether a burst overlaps depends on timing
(measured 2026-10-07: one unlocked burst let 11 of 12 through against a cap of 9, the
next let 9). A barrier releases every reservation at once just before the lock, so
an unlocked recorder over-reserves on every run, not by chance.
"""
import asyncio
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGE_CAPS
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.unit.test_g0_call_ledger import _Provider, _req

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="needs PostgreSQL row locks",
)

T = "translate_plan_presentations"


BURST = PRESENTATION_STAGE_CAPS[T] + 3
_released = threading.Barrier(BURST, timeout=20)
_waited = threading.local()


@pytest.fixture(autouse=True)
def _claim_released_together(monkeypatch):
    from app.features.plan_generation.infrastructure import job_repo

    real = job_repo.claim_is_current

    def claim_is_current(db, *, job_id, exclusive=False, **kw):
        # Each burst thread's first exclusive claim is its reservation.
        if exclusive and threading.current_thread().name.startswith("burst") and not getattr(_waited, "done", False):
            _waited.done = True
            _released.wait()
        return real(db, job_id=job_id, exclusive=exclusive, **kw)

    monkeypatch.setattr(job_repo, "claim_is_current", claim_is_current)
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield
    call_ledger._CONTEXT.set(None)


def test_a_burst_inside_a_generation_reserves_no_presentation_at_all():
    """THREE CALLS (owner, 2026-10-09): a generation makes no presentation request.
    Its presentation cap is therefore zero, and a concurrent burst reserves exactly
    that: every request is refused before dispatch and leaves no row. (A doctor-edit
    refresh reserves under its own lock and cap: test_presentation_refresh_durability.)"""
    from app.features.plan_generation.application.dispatch_budget import LogicalCallContractRefused
    from tests.unit.test_g0_call_ledger import _rows

    job_id = "concurrent-presentation-quota"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=3)
    provider = _Provider("ok")
    leaf = RecordingLLMProvider(provider)

    async def run():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1, thread_name_prefix="serial"))
        for stage in ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"):
            await leaf.call_with_tool(replace(_req(), generation_stage=stage))
        burst = await asyncio.gather(*(leaf.call_with_tool(replace(_req(), generation_stage=T))
                                       for _ in range(BURST)), return_exceptions=True)
        assert all(isinstance(r, LogicalCallContractRefused) for r in burst), [type(r).__name__ for r in burst]
        assert provider.calls == 3

    asyncio.run(asyncio.wait_for(run(), 60))
    assert [r["stage"] for r in _rows(job_id) if r["stage"] == T] == []


def test_concurrent_claims_of_one_clinical_stage_send_exactly_one_request():
    """EXACTLY THREE PAID CALLS: VERIFY is one request in the job's life, also
    across processes. Each request here runs under its OWN call-ledger context
    (as two worker processes holding the same job would), so no in-memory count
    can refuse it: all are released together just before the job row's
    exclusive lock, and the lock alone must let exactly one reserve and send.
    Every other is refused before the wire (PhysicalCallCapReached) and leaves
    no row. Without the lock (SQLite, or a stubbed claim) more than one is sent."""
    from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached
    from tests.unit.test_g0_call_ledger import _rows

    job_id = "concurrent-verify-once"
    V = "verify_complete_artifact"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=3)
    provider = _Provider("ok")
    leaf = RecordingLLMProvider(provider)

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1, thread_name_prefix="serial"))
        for stage in ("assess_patient_context", "author_grounded_rehabilitation_plan"):
            await leaf.call_with_tool(replace(_req(), generation_stage=stage))
        loop.set_default_executor(ThreadPoolExecutor(BURST, thread_name_prefix="burst"))

        async def own_process():
            call_ledger.begin(job_id, 1, physical_call_cap=3)  # this task's context only
            return await leaf.call_with_tool(replace(_req(), generation_stage=V))

        burst = await asyncio.gather(*(own_process() for _ in range(BURST)), return_exceptions=True)
        refused = [r for r in burst if isinstance(r, BaseException)]
        assert len(burst) - len(refused) == 1, [type(r).__name__ for r in burst]
        assert all(isinstance(r, PhysicalCallCapReached) for r in refused), [type(r).__name__ for r in refused]
        assert provider.calls == 3

    asyncio.run(asyncio.wait_for(run(), 60))
    assert [r["stage"] for r in _rows(job_id)].count(V) == 1
