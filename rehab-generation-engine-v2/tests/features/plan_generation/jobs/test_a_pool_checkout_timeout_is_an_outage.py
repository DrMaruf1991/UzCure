"""OM-15, DA-7: a pool checkout that timed out is the database being unreachable.

SQLAlchemy raises `sqlalchemy.exc.TimeoutError` ("QueuePool limit ... reached,
connection timed out") when every pooled connection is busy for longer than the
pool timeout. No statement reached PostgreSQL, so it is an outage of this
process's database, exactly like a refused connection. `is_db_outage` did not
know it (it reads SQLSTATEs and DBAPI connection errors only), so:

* `retry_db_outage` did not wait it out: the write that records a PAID answer
  was tried once, the call row stayed `pending`, and the patient's next
  Generate and the job's Retry read it as an unresolved, possibly billed
  dispatch (the C4 probe's consequence, with a pool timeout as the trigger);
* `technical_failure_summary` did not name it DATABASE_UNAVAILABLE, so a pool
  timeout after a paid call reached the doctor as CANDIDATE_TECHNICAL_FAILURE.

The worker's own `_db_unreachable` already counted a pool timeout as an outage
(worker.py), a second, wider definition beside `is_db_outage`.

Offline: in-memory SQLite (`factory`), the real recording leaf, checkpoint,
job repo and unresolved-dispatch code, and an in-process fake provider.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.technical_failure import technical_failure_summary
from app.features.plan_generation.infrastructure import call_recorder as recorder_module
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
from app.features.plan_generation.infrastructure.unresolved_dispatch import unresolved_patient_job
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep, request, response

JOB = "pool-timeout-outage-job"
PATIENT, CLINIC, DOCTOR = 43, 12, 8


def _pool_timeout() -> PoolTimeout:
    return PoolTimeout(
        "QueuePool limit of size 5 overflow 10 reached, connection timed out, timeout 30.00"
    )


@pytest.fixture(autouse=True)
def _ledger_context():
    yield
    call_ledger._CONTEXT.set(None)


@pytest.fixture(autouse=True)
def _no_outage_wait(monkeypatch):
    from app.core import db_retry

    async def instant(_seconds):
        return None

    monkeypatch.setattr(db_retry.asyncio, "sleep", instant)


def _seed(factory) -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=DOCTOR,
                clinic_id=CLINIC,
                patient_id=PATIENT,
                request_payload={},
                request_hash="h",
                status="running",
                worker_id=get_worker_id(),
                attempt_count=1,
            )
        )
        db.commit()


async def test_a_pool_timeout_after_the_answer_still_records_the_paid_call(factory, monkeypatch):
    _seed(factory)
    call_ledger.begin(JOB, 1)
    real = recorder_module.db_in_thread
    writes: list = []

    async def pool_exhausted_on_finalise(fn):
        writes.append(fn)
        if len(writes) == 2:  # 1st: reservation insert, 2nd: the finalise after the answer
            raise _pool_timeout()
        return await real(fn)

    monkeypatch.setattr(recorder_module, "db_in_thread", pool_exhausted_on_finalise)
    leaf = SequenceProvider(response())
    checkpoint = SqlCandidateCheckpoint(
        subject={"job_id": JOB, "patient_id": PATIENT, "clinic_id": CLINIC, "doctor_id": DOCTOR},
        policy_hash=load_configured_policy().policy_hash(),
        worker_id=get_worker_id(),
    )
    answer = await CandidateRecoveryProvider(
        RecordingLLMProvider(leaf), checkpoint, sleep=no_sleep
    ).call_with_tool(request())
    assert answer.tool_input == response().tool_input
    assert len(leaf.requests) == 1, "the vendor was asked once"

    with factory() as db:
        call = db.query(PlanGenerationCall).filter_by(job_id=JOB).one()
        assert call.outcome == "completed", (
            "a pool checkout timeout was not waited out: the paid answer's record stayed pending"
        )
        db.query(PlanGenerationJob).filter_by(id=JOB).update(
            {"status": "failed", "error_code": "PROVIDER_TIMEOUT", "worker_id": None}
        )
        db.commit()
        assert unresolved_patient_job(db, patient_id=PATIENT, clinic_id=CLINIC) is None


async def test_a_pool_timeout_before_the_reservation_is_waited_out(factory, monkeypatch):
    _seed(factory)
    call_ledger.begin(JOB, 1)
    real = recorder_module.db_in_thread
    writes: list = []

    async def pool_exhausted_once(fn):
        writes.append(fn)
        if len(writes) == 1:
            raise _pool_timeout()
        return await real(fn)

    monkeypatch.setattr(recorder_module, "db_in_thread", pool_exhausted_once)
    leaf = SequenceProvider(response())
    answer = await RecordingLLMProvider(leaf).call_with_tool(request())
    assert answer.tool_input == response().tool_input
    with factory() as db:
        assert db.query(PlanGenerationCall).filter_by(job_id=JOB).one().outcome == "completed"


def test_a_pool_timeout_that_outlasts_the_wait_is_named_database_unavailable():
    from app.core.db_retry import is_db_outage

    assert is_db_outage(_pool_timeout())
    summary = technical_failure_summary(_pool_timeout())
    assert summary["code"] == "DATABASE_UNAVAILABLE", summary


def test_one_definition_of_an_unreachable_database():
    from sqlalchemy.exc import DisconnectionError

    from app.core.db_retry import is_db_outage
    from app.features.plan_generation.jobs.worker import _db_unreachable

    for exc in (_pool_timeout(), DisconnectionError("connection found dead"), ValueError("bug")):
        assert _db_unreachable(exc) == is_db_outage(exc), type(exc).__name__
