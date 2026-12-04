"""The job's six-call budget is durable across retries (0efadeed, 2026-09-24;
dispatch_budget: "A new budget requires a new generation ID, never a retry of
this job"). This superseded the 2026-09-12 ruling that a retry opened a fresh
cap of six. A retry that cannot complete within what is left is refused before
it spends anything, and nothing a re-claim or a retry does resets the count."""

from __future__ import annotations

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.worker import _prior_physical_calls
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_JOB = "p2t5-episode-job"
# An authoring-layer failure that spent all six of its calls: assess, author,
# two verification batches (one retried) and the repair.
_SPENT = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
    "verify_complete_artifact",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
)


def _purge(session) -> None:
    for model, column in (
        (PlanGenerationCall, PlanGenerationCall.job_id),
        (PlanGenerationEvent, PlanGenerationEvent.job_id),
        (PlanGenerationJob, PlanGenerationJob.id),
    ):
        session.query(model).filter(column == _JOB).delete(synchronize_session=False)
    session.commit()


@pytest.fixture
def db():
    # The recorder writes through its own SessionLocal sessions: the shared engine.
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
        ],
    )
    session = SessionLocal()
    _purge(session)
    seed(session, clinics=[3], users=[7]); session.commit()
    session.add(
        PlanGenerationJob(
            id=_JOB,
            doctor_id=7,
            clinic_id=3,
            request_payload={},
            request_hash="p2t5-episode",
            status="failed",
            progress_step="verify_complete_artifact",
            error_code="CANDIDATE_TECHNICAL_FAILURE:claim_unverified",
            attempt_count=1,
        )
    )
    session.add_all(
        PlanGenerationCall(job_id=_JOB, attempt_no=1, stage=stage, call_index=index, outcome="completed")
        for index, stage in enumerate(_SPENT)
    )
    session.commit()
    yield session
    call_ledger._CONTEXT.set(None)
    _purge(session)
    session.close()


async def test_a_retry_after_the_six_calls_are_spent_is_refused_and_spends_nothing(db):
    repo = SqlJobRepo(db)
    calls_before = db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).count()
    events_before = db.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id == _JOB).count()
    outcome = await repo.requeue_for_manual_retry(
        job_id=_JOB, doctor_id=7, clinic_id=3, max_manual_retries=2
    )
    assert outcome == "exhausted"
    db.expire_all()
    job = db.get(PlanGenerationJob, _JOB)
    assert job.status == "failed", "a refused retry leaves the job as it was"
    assert db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).count() == calls_before
    assert db.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id == _JOB).count() == events_before


async def test_a_re_claim_cannot_reset_the_count(db):
    # The fixture's job spent six requests under the earlier six-call cap; the
    # cap is five now (owner decision X-SM), and the count stays what it is.
    spent = await _prior_physical_calls(db, _JOB)
    assert spent >= MAX_PHYSICAL_CALLS_PER_JOB
    outcome = await SqlJobRepo(db).requeue_for_manual_retry(
        job_id=_JOB, doctor_id=7, clinic_id=3, max_manual_retries=2
    )
    assert outcome == "exhausted"
    assert await _prior_physical_calls(db, _JOB) == spent


async def test_every_durable_reservation_counts_even_under_an_old_stage_label(db):
    # d71d8725 (2026-09-21): the count fails closed. Rows the retired
    # sixteen-stage pipeline wrote are still requests that were reserved, so
    # they consume the budget ("Unknown stage labels also consume budget").
    db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == _JOB).delete()
    db.add_all(
        PlanGenerationCall(job_id=_JOB, attempt_no=1, stage=stage, call_index=index)
        for index, stage in enumerate(["clinical_interpretation", "claim_grounding"] * 5 + ["plan_generation"])
    )
    db.commit()
    assert await _prior_physical_calls(db, _JOB) == 11
    db.add(PlanGenerationCall(job_id=_JOB, attempt_no=2, stage="assess_patient_context", call_index=11))
    db.commit()
    assert await _prior_physical_calls(db, _JOB) == 12
