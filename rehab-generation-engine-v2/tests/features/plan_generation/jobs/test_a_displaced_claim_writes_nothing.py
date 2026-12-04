"""A displaced claim writes nothing, even from the process that re-claimed the
job (durability review F5, A-DUR-10).

worker_id is per process, so it cannot tell two claims of one job apart. A
write still running in an executor thread after its task was cancelled passed
the old fence as soon as the same process re-claimed the job. The claim's own
attempt number, carried in the call-ledger context, is the per-claim token.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.call_recorder import (
    ClaimNotCurrentError,
    RecordingLLMProvider,
)
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    SqlCandidateCheckpoint,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs import worker
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_JOB = "zombie-claim-job"
_SUBJECT = {"job_id": _JOB, "patient_id": 5, "clinic_id": 3, "doctor_id": 7}
_USAGE = {
    "call_entries": [
        {
            "model": "gpt-5.6-terra",
            "input_tokens": 10,
            "output_tokens": 5,
            "latency_ms": 9,
            "estimated_cost_usd": 0.01,
            "generation_stage": "assess_patient_context",
        }
    ]
}


def _purge(session) -> None:
    for model, column in (
        (LLMUsageLog, LLMUsageLog.job_id),
        (PlanGenerationCall, PlanGenerationCall.job_id),
        (PlanGenerationEvent, PlanGenerationEvent.job_id),
        (PlanGenerationJob, PlanGenerationJob.id),
    ):
        session.query(model).filter(column == _JOB).delete(synchronize_session=False)
    session.commit()


@pytest.fixture
def db():
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            LLMUsageLog.__table__,
            AiSuggestedExercise.__table__,
        ],
    )
    session = SessionLocal()
    _purge(session)
    seed(session, users=[7], patients=[(5, 3)]); session.commit()
    # The SAME process holds the job again, on its second claim.
    session.add(
        PlanGenerationJob(
            id=_JOB,
            doctor_id=7,
            clinic_id=3,
            patient_id=5,
            request_payload={},
            request_hash="zombie",
            status="running",
            progress_step="assess_patient_context",
            worker_id=get_worker_id(),
            attempt_count=2,
        )
    )
    session.commit()
    yield session
    call_ledger._CONTEXT.set(None)
    _purge(session)
    session.close()


def _row(db):
    db.expire_all()
    return db.get(PlanGenerationJob, _JOB)


def _usage_rows_after_recording(db) -> int:
    usage_db = SessionLocal()
    try:
        worker._record_generation_usage(usage_db, 7, 5, 3, _USAGE, success=True)
    finally:
        usage_db.close()
    return db.query(LLMUsageLog).filter(LLMUsageLog.job_id == _JOB).count()


async def test_the_current_claim_still_writes(db):
    call_ledger.begin(_JOB, 2)
    assert await SqlJobRepo(db).heartbeat(job_id=_JOB) is True


async def test_a_displaced_claim_writes_nothing_to_the_job_row(db):
    call_ledger.begin(_JOB, 1)  # the first claim, still running in a thread
    repo = SqlJobRepo(db)
    assert await repo.heartbeat(job_id=_JOB) is False
    assert await repo.update_progress(job_id=_JOB, step="verify_complete_artifact") is False
    assert await repo.mark_succeeded(job_id=_JOB, result={"verdict": "proceed"}) is False
    assert await repo.mark_failed(job_id=_JOB, code="PROVIDER_TIMEOUT", message="late") is False
    await repo.mark_needs_clinician_input(job_id=_JOB, assessment={"reason": "late"})
    assert await repo.requeue_at_budget_boundary(job_id=_JOB) is False
    row = _row(db)
    assert (row.status, row.progress_step, row.attempt_count) == (
        "running",
        "assess_patient_context",
        2,
    )
    assert db.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id == _JOB).count() == 0


# One test per side table, so each fence is seen failing on its own (review Minor 4).
# The audit row's fence is driven through the real worker in
# tests/unit/test_a_failed_generation_is_alertable.py.


async def test_a_displaced_claim_writes_no_checkpoint(db):
    from tests.unit.test_candidate_durable_recovery import SequenceProvider, request, response

    call_ledger.begin(_JOB, 1)
    checkpoint = SqlCandidateCheckpoint(subject=_SUBJECT, policy_hash="p", worker_id=get_worker_id())
    with pytest.raises(ClaimNotCurrentError):
        await checkpoint.write("llm:assess", {"state": "pending"})
    # The candidate path: a CandidateRecoveryError here became a layer failure
    # the worker recorded and logged at ERROR. The claim's refusal passes the
    # pipeline's `except Exception` handlers to the worker's quiet stop.
    provider = SequenceProvider(response())
    with pytest.raises(ClaimNotCurrentError):
        await CandidateRecoveryProvider(provider, checkpoint).call_with_tool(request())
    assert provider.requests == []
    assert _row(db).candidate_checkpoint_json is None


async def test_a_displaced_claim_writes_no_call_ledger_row(db):
    call_ledger.begin(_JOB, 1)
    with pytest.raises(ClaimNotCurrentError):
        await RecordingLLMProvider(object(), record_artifacts=False)._insert_pending(
            call_ledger.current(), 0, "assess_patient_context", "sha", SimpleNamespace()
        )
    assert db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).count() == 0


async def test_a_displaced_claim_writes_no_usage_rows(db):
    call_ledger.begin(_JOB, 1)
    assert _usage_rows_after_recording(db) == 0
    call_ledger.begin(_JOB, 2)  # the owner's rows still land (log_llm_usage swallows errors)
    assert _usage_rows_after_recording(db) == 1


async def test_a_displaced_claim_writes_no_evidence_ledger_row(db, monkeypatch):
    """The plan's audit row is inserted only inside the fenced success UPDATE that
    matched: a displaced claim's success write matches nothing and inserts nothing."""
    from app.features.plan_generation.infrastructure import job_repo

    inserted: list = []
    monkeypatch.setattr(job_repo, "_insert_audit_row", lambda db, entry, job_id: inserted.append(entry))
    call_ledger.begin(_JOB, 1)
    entry = SimpleNamespace(plan_id="audit-row")
    assert await SqlJobRepo(db).mark_succeeded(job_id=_JOB, result={"verdict": "proceed"}, evidence_ledger=entry) is False
    assert inserted == []
    call_ledger.begin(_JOB, 2)  # the owner's success inserts it, once
    assert await SqlJobRepo(db).mark_succeeded(job_id=_JOB, result={"verdict": "proceed"}, evidence_ledger=entry) is True
    assert inserted == [entry]


async def test_a_failed_claim_read_writes_no_usage_rows_and_does_not_raise(db, monkeypatch):
    """Raising here would skip record_usage and the canonical replay that follow
    it in the worker's finally, for good on a job that already succeeded
    (review Minor 1)."""

    def _unreachable(*args, **kwargs):
        raise OperationalError("SELECT", {}, Exception("server closed the connection"))

    monkeypatch.setattr(worker, "claim_is_current", _unreachable)
    call_ledger.begin(_JOB, 2)
    assert _usage_rows_after_recording(db) == 0


async def test_a_displaced_claim_cannot_dispatch_a_call(db):
    """No ledger row means no dispatch: the spend would reach no durable store."""
    dispatched: list = []

    class _Inner:
        async def call_with_tool(self, request):
            dispatched.append(request)
            return SimpleNamespace(tool_input={})

    call_ledger.begin(_JOB, 1)
    with pytest.raises(ClaimNotCurrentError):
        await RecordingLLMProvider(_Inner()).call_with_tool(
            SimpleNamespace(generation_stage="assess_patient_context")
        )
    assert dispatched == []


async def test_the_current_claim_finalises_its_own_call_after_a_cancel(db):
    """A cancel leaves the claim in place, so its ledger row must still end truthfully."""
    call_ledger.begin(_JOB, 2)
    recorder = RecordingLLMProvider(object(), record_artifacts=False)
    row_id = await recorder._insert_pending(
        call_ledger.current(), 0, "assess_patient_context", "sha", SimpleNamespace()
    )
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).update({"status": "cancelled"})
    db.commit()
    await recorder._finalise(row_id, "cancelled", {}, "CancelledError", 5, None)
    db.expire_all()
    assert db.get(PlanGenerationCall, row_id).outcome == "cancelled"


async def test_a_displaced_claim_cannot_finalise_a_call(db):
    row = PlanGenerationCall(job_id=_JOB, attempt_no=1, stage="assess_patient_context")
    db.add(row)
    db.commit()
    call_ledger.begin(_JOB, 1)
    await RecordingLLMProvider(object(), record_artifacts=False)._finalise(
        row.id, "completed", {"input_tokens": 10}, None, 5, None
    )
    db.expire_all()
    assert db.get(PlanGenerationCall, row.id).outcome == "pending"


async def test_a_displaced_claim_cannot_replay_usage_rows(db):
    db.add(PlanGenerationCall(job_id=_JOB, attempt_no=2, stage="assess_patient_context"))
    db.commit()

    def _replay_rows() -> int:
        replay_db = SessionLocal()
        try:
            worker._canonical_usage_if_claim_current(replay_db, job_id=_JOB)
        finally:
            replay_db.close()
        return db.query(LLMUsageLog).filter(LLMUsageLog.job_id == _JOB).count()

    call_ledger.begin(_JOB, 1)
    assert _replay_rows() == 0
    call_ledger.begin(_JOB, 2)  # the owner's replay still writes
    assert _replay_rows() == 1


async def test_a_displaced_claim_cannot_restate_the_usage_of_a_finished_job(db):
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).update(
        {"status": "succeeded", "stage_usage_json": {"assess_patient_context": {"calls": 1}}}
    )
    db.commit()
    call_ledger.begin(_JOB, 1)
    await SqlJobRepo(db).record_usage(job_id=_JOB, totals={"estimated_cost_usd": 9.99})
    assert _row(db).stage_usage_json == {"assess_patient_context": {"calls": 1}}


async def test_the_claim_records_its_own_attempt(db):
    db.query(PlanGenerationJob).filter(PlanGenerationJob.id == _JOB).update(
        {"status": "queued", "worker_id": None}
    )
    db.commit()
    repo = SqlJobRepo(db)
    assert await repo.mark_running(job_id=_JOB, worker_id=get_worker_id()) is True
    assert repo.claimed_attempt == 3
