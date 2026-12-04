"""A manual retry is admitted against the SAME physical cap the recorder enforces (B2B item 5).

The retry admission (`candidate_checkpoint.retry_fits_physical_budget`, called by
the retry route and by `SqlJobRepo.requeue_for_manual_retry`) once counted against
5 while the recorder admitted 6 after a registry-gap continuation (SPEC-ORCHESTRATOR).
Under the three-call contract (owner, 2026-10-09) nothing raises the cap: both
read `dispatch_budget.physical_call_cap`, three. A job recorded before, holding a
gap-continuation row and a checkpoint entry for it, is still read without error
and its row counts like any other recorded request.
"""

from __future__ import annotations

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.dispatch_budget import physical_call_cap
from app.features.plan_generation.application.generation_condition import (
    RETIRED_GAP_CONTINUATION_STAGE as GAP_CONTINUATION_STAGE,
)
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    retry_fits_physical_budget,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_JOB = "b2b-gap-retry-job"
_CHECKPOINT = {
    "entries": {
        "llm:assess_patient_context:a": {"state": "complete"},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete"},
        f"llm:{GAP_CONTINUATION_STAGE}:c": {"state": "complete"},
        "llm:verify_complete_artifact:d": {"state": "failed"},
    }
}


def _purge(session) -> None:
    for model, column in (
        (PlanGenerationCall, PlanGenerationCall.job_id),
        (PlanGenerationEvent, PlanGenerationEvent.job_id),
        (PlanGenerationJob, PlanGenerationJob.id),
    ):
        session.query(model).filter(column == _JOB).delete(synchronize_session=False)
    session.commit()


def _seed(session, stages) -> None:
    seed(session, clinics=[3], users=[7])
    session.commit()
    session.add(
        PlanGenerationJob(
            id=_JOB, doctor_id=7, clinic_id=3, request_payload={}, request_hash="b2b-gap-retry",
            status="failed", progress_step="verify_complete_artifact",
            error_code="LLM_TIMEOUT", attempt_count=1,
            candidate_checkpoint_json=_CHECKPOINT,
        )
    )
    session.add_all(
        PlanGenerationCall(job_id=_JOB, attempt_no=1, stage=stage, call_index=index, outcome="completed")
        for index, stage in enumerate(stages)
    )
    session.commit()


@pytest.fixture
def db():
    create_tables(
        engine,
        [PlanGenerationJob.__table__, PlanGenerationEvent.__table__, PlanGenerationCall.__table__],
    )
    session = SessionLocal()
    _purge(session)
    yield session
    call_ledger._CONTEXT.set(None)
    _purge(session)
    session.close()


def test_the_admission_rule_is_the_recorders_cap():
    assert physical_call_cap(None) == 3
    # Two recorded: one request is left, exactly as the recorder admits.
    assert retry_fits_physical_budget(1, 2)
    assert not retry_fits_physical_budget(2, 2)
    assert not retry_fits_physical_budget(1, 3)


async def test_a_historical_gap_continuation_row_counts_like_any_recorded_request(db):
    """The old checkpoint (with its gap entry) loads; the row raises no cap."""
    _seed(db, ("assess_patient_context", "author_grounded_rehabilitation_plan", GAP_CONTINUATION_STAGE))
    outcome = await SqlJobRepo(db).requeue_for_manual_retry(
        job_id=_JOB, doctor_id=7, clinic_id=3, max_manual_retries=2
    )
    assert outcome == "exhausted"


async def test_the_same_five_requests_without_a_continuation_are_still_refused(db):
    _seed(db, ("assess_patient_context", "author_grounded_rehabilitation_plan",
               "verify_complete_artifact", "verify_complete_artifact", "verify_complete_artifact"))
    outcome = await SqlJobRepo(db).requeue_for_manual_retry(
        job_id=_JOB, doctor_id=7, clinic_id=3, max_manual_retries=2
    )
    assert outcome == "exhausted"
