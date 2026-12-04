"""claim_is_current's FOR SHARE lock holds off a requeue until the side-table
write commits, and cannot deadlock the claim's own terminal write (P2-T4,
review Minor 2). Row locks are a no-op on SQLite, so this runs on PostgreSQL only.
"""

from __future__ import annotations

import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.call_recorder import (
    ClaimNotCurrentError,
    RecordingLLMProvider,
)
from app.features.plan_generation.infrastructure.job_repo import (
    SqlJobRepo,
    claim_fence,
    claim_is_current,
)
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="Row locks need PostgreSQL",
)

_JOB = "share-lock-claim-job"


@pytest.fixture(autouse=True)
def _running_job():
    with SessionLocal() as session:
        seed(session, users=[7], patients=[(5, 3)]); session.commit()
        session.add(
            PlanGenerationJob(
                id=_JOB,
                doctor_id=7,
                clinic_id=3,
                patient_id=5,
                request_payload={},
                request_hash="share-lock",
                status="running",
                worker_id=get_worker_id(),
                attempt_count=2,
            )
        )
        session.commit()
    call_ledger.begin(_JOB, 2)
    yield
    call_ledger._CONTEXT.set(None)


def _requeue(session) -> int:
    return (
        session.query(PlanGenerationJob)
        .filter(PlanGenerationJob.id == _JOB, PlanGenerationJob.status == "running")
        .update({"status": "queued", "worker_id": None}, synchronize_session=False)
    )


def _a_backend_waits_on_a_lock() -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with engine.connect() as probe:
            waiting = probe.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            ).scalar()
        if waiting:
            return True
        time.sleep(0.05)
    return False


def test_a_requeue_waits_for_the_side_table_write_to_commit():
    s1, s2 = SessionLocal(), SessionLocal()
    try:
        assert claim_is_current(s1, job_id=_JOB) is True  # s1's transaction stays open
        s2.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(OperationalError):  # LockNotAvailable
            _requeue(s2)
        s2.rollback()

        s1.add(PlanGenerationCall(job_id=_JOB, attempt_no=2, stage="assess_patient_context"))
        s1.commit()
        assert _requeue(s2) == 1
        s2.commit()
    finally:
        s1.close()
        s2.close()


async def test_a_requeue_that_commits_first_fences_the_claim_out():
    call_ledger.begin(_JOB, 2)
    with SessionLocal() as s2:
        assert _requeue(s2) == 1
        s2.commit()
    with SessionLocal() as s1:
        assert claim_is_current(s1, job_id=_JOB) is False
    with pytest.raises(ClaimNotCurrentError):
        await RecordingLLMProvider(object(), record_artifacts=False)._insert_pending(
            call_ledger.current(), 0, "assess_patient_context", "sha", SimpleNamespace()
        )


def test_the_share_lock_cannot_deadlock_the_claims_own_terminal_write():
    """s1 holds FOR SHARE (as _ledger_if_claim_current does), a heartbeat blocks on
    it, and s1 then upgrades to the terminal UPDATE: no DeadlockDetected."""

    def _beat() -> bool:
        with SessionLocal() as s2:
            return asyncio.run(SqlJobRepo(s2).heartbeat(job_id=_JOB))

    s1 = SessionLocal()
    try:
        assert claim_is_current(s1, job_id=_JOB) is True
        with ThreadPoolExecutor(max_workers=1) as pool:
            beat = pool.submit(_beat)
            assert _a_backend_waits_on_a_lock(), "the heartbeat never blocked on the share lock"
            won = (
                s1.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == _JOB,
                    PlanGenerationJob.status == "running",
                    *claim_fence(_JOB),
                )
                .update({"status": "succeeded"}, synchronize_session=False)
            )
            s1.commit()
            assert won == 1
            assert beat.result(timeout=10) is False
    finally:
        s1.close()
