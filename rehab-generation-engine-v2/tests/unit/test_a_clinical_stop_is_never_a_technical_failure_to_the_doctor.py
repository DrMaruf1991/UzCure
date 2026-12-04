"""HX C-C8(a): "holds stored as `failed`; no outcome column" (C-jobs audit H6, 2026-09-03).

The audit found clinical holds written as `status='failed'`
(SAFETY_INTERPRETATION_BLOCKED*, CLAIM_EVIDENCE_BLOCKED*), three with no
failure class, so the doctor-facing outcome had to be guessed from the error
code. In v2:

* a clinical HOLD/BLOCK is the terminal state `needs_clinician_input`
  (candidate_runner raises ClinicalContextNeedsInput), never `failed`;
* every clinical stop that does end as `failed` (an author abstention, an acute
  signal under a privacy stop, a safety block) gets failure_class `clinical`
  on the same write, and the job record's outcome comes from ONE projection,
  generation_episode.public_failure, which the job route exposes as
  outcome_kind (routes.py:1315). A stored outcome column would be a second copy
  of that projection that could disagree with it.

Driven through the real job repository writes on the SQLite test database.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.domain import errors
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.notification import Notification
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.services.generation_episode import FAILURE_CLINICAL, public_failure
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID, _CID = 90311, 7


@pytest.fixture
def db():
    create_tables(
        engine,
        [PlanGenerationJob.__table__, PlanGenerationEvent.__table__,
                PlanGenerationCall.__table__, Notification.__table__],
    )
    s = SessionLocal()
    seed(s, clinics=[_CID], users=[_DID])
    s.commit()

    def purge():
        s.rollback()  # a test that failed mid-flush must not poison the cleanup
        ids = [r[0] for r in s.query(PlanGenerationJob.id).filter(PlanGenerationJob.doctor_id == _DID)]
        if ids:
            s.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id.in_(ids)).delete(
                synchronize_session=False)
        s.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        s.commit()

    purge()
    try:
        yield s
        purge()
    finally:
        s.close()


def _running(db, job_id: str) -> SqlJobRepo:
    db.add(PlanGenerationJob(
        id=job_id, doctor_id=_DID, clinic_id=_CID, status="queued", progress_step="queued",
        request_payload={"output_language": "en"}, request_hash=job_id,
        created_at=datetime.now(timezone.utc),
    ))
    db.commit()
    repo = SqlJobRepo(db)
    assert asyncio.run(repo.mark_running(job_id=job_id, worker_id="w-cc8"))
    return repo


@pytest.mark.parametrize("code", [
    "CANDIDATE_HELD:author_abstained:contraindicated",
    "CANDIDATE_HELD:author_abstained:insufficient_information",
    "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP",
    "SAFETY_BLOCKED",
    "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required",
    "CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected",
    "LATERALITY_MISMATCH",
])
def test_a_clinical_stop_written_as_failed_reads_clinical_and_offers_no_retry(db, code):
    job_id = f"cc8-{abs(hash(code)) % 10**8}"
    repo = _running(db, job_id)
    assert asyncio.run(repo.mark_failed(job_id=job_id, code=code, message="m", worker_id="w-cc8"))
    row = db.query(PlanGenerationJob).filter_by(id=job_id).one()
    assert row.failure_class == FAILURE_CLINICAL, f"{code} stored without its clinical class"
    record = asyncio.run(repo.get(job_id=job_id, doctor_id=_DID, clinic_id=_CID))
    assert public_failure(record.status, record.error_code) == ("clinical", False)


def test_a_clinical_hold_is_its_own_terminal_state_not_failed(db):
    repo = _running(db, "cc8-hold")
    asyncio.run(repo.mark_needs_clinician_input(
        job_id="cc8-hold", assessment={"hold": True}, worker_id="w-cc8"))
    record = asyncio.run(repo.get(job_id="cc8-hold", doctor_id=_DID, clinic_id=_CID))
    assert record.status == "needs_clinician_input" and record.error_code is None
    assert public_failure(record.status, record.error_code) == ("clinical", None)


def test_every_safety_block_type_projects_clinical():
    """The class, not a list: every exception type that IS a safety block."""
    seen: set[type] = set()
    stack = [errors.SafetyVerdictBlocked]
    while stack:
        cls = stack.pop()
        seen.add(cls)
        stack.extend(c for c in cls.__subclasses__() if c not in seen)
    for cls in seen:
        assert public_failure("failed", cls.code) == ("clinical", False), cls.__name__
