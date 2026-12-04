"""A paid answer is recorded even when the database blips the moment it arrives.

The call ledger reserves a row before every provider request and finalises it
with the outcome and usage after the answer. The reservation already waited out
a database outage (`retry_db_outage`), but the finalise write was tried once and
its error swallowed. One connection reset after the vendor answered left the
paid call `pending` with no usage: the answer was used, the spend was invisible,
and a later failure of the job read the stale `pending` row as an unresolved
dispatch, so Retry answered `not_retryable` and every new Generate for the
patient was refused (audit C, probe C4, against engine 59eb4abf, 2026-10-01).

Offline: in-memory SQLite (`factory`), the real recording leaf, checkpoint,
job repo and unresolved-dispatch code, and an in-process fake provider.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure import call_recorder as recorder_module
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.unresolved_dispatch import unresolved_patient_job
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep, request, response

JOB = "paid-answer-blip-job"
PATIENT, CLINIC, DOCTOR = 41, 11, 7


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


async def test_a_connection_reset_after_the_answer_still_records_the_paid_call(factory, monkeypatch):
    _seed(factory)
    call_ledger.begin(JOB, 1)
    real = recorder_module.db_in_thread
    writes: list = []

    async def reset_on_finalise(fn):
        writes.append(fn)
        if len(writes) == 2:  # 1st: reservation insert, 2nd: the finalise after the answer
            raise OperationalError("UPDATE", {}, Exception("connection reset"), connection_invalidated=True)
        return await real(fn)

    monkeypatch.setattr(recorder_module, "db_in_thread", reset_on_finalise)
    leaf = SequenceProvider(response())
    checkpoint = SqlCandidateCheckpoint(
        subject={"job_id": JOB, "patient_id": PATIENT, "clinic_id": CLINIC, "doctor_id": DOCTOR},
        policy_hash=load_configured_policy().policy_hash(),
        worker_id=get_worker_id(),
    )
    answer = await CandidateRecoveryProvider(RecordingLLMProvider(leaf), checkpoint, sleep=no_sleep).call_with_tool(
        request()
    )
    assert answer.tool_input == response().tool_input
    assert len(leaf.requests) == 1, "the vendor was asked once"

    with factory() as db:
        call = db.query(PlanGenerationCall).filter_by(job_id=JOB).one()
        assert call.outcome == "completed", "the paid answer's record was lost to one connection reset"

        # A later, unrelated failure of the job must stay retryable, and the
        # patient must not be blocked by a call that in fact completed.
        db.query(PlanGenerationJob).filter_by(id=JOB).update(
            {"status": "failed", "error_code": "PROVIDER_TIMEOUT", "progress_step": "author_grounded_rehabilitation_plan", "worker_id": None}
        )
        db.commit()
        assert unresolved_patient_job(db, patient_id=PATIENT, clinic_id=CLINIC) is None
        outcome = await SqlJobRepo(db).requeue_for_manual_retry(
            job_id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC, max_manual_retries=2
        )
        assert outcome != "not_retryable", outcome
