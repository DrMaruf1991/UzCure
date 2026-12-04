"""`approving` must not be a one-way door.

`claim_for_approval` flips a job succeeded -> approving as an atomic
compare-and-swap, then `write_approved_plan` commits the rehab_plans tree in
its OWN transaction, and only then does `mark_approved` commit the job row. The
three steps are not one unit, so a process death between step 2 and step 3
leaves:

  * the plan row COMMITTED, with nothing pointing at it (rehab_plans carries no
    job_id column -- see SqlPlanWriter._resolve_ledger_plan_id, which says the
    same thing about the evidence ledger), and
  * the job row parked in `approving` forever.

From there the doctor can do NOTHING: ApprovePlanUseCase requires
`status == "succeeded"` and RejectPlanUseCase requires
`status in {"succeeded", "running"}`, and `recover_orphaned_jobs` deliberately
does not sweep `approving` (it is not in `_ORPHAN_STATUSES`, and it must never
be -- re-queueing would re-run a paid generation for a plan that already
exists).

`recover_stuck_approvals` is the missing path. It never re-runs generation. It
decides by EVIDENCE: if this job's approval already committed its plan, it
finishes the approval forward onto that exact plan; if it did not, it releases
the claim back to `succeeded` so the doctor can approve or reject again. A
claim young enough to belong to a live request is not touched at all.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import pytest

from tests._reference_rows import seed

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    RejectPlanUseCase,
)
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    JobNotApprovable,
)
from app.features.plan_generation.application.presentation_authority import active_contract
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.recovery import (
    APPROVAL_CLAIM_STALE_SECONDS,
    recover_orphaned_jobs,
    recover_stuck_approvals,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.rehab_plan import RehabPlan
from app.models.clinic import Clinic
from app.models.user import User
from app.models.patient import Patient
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.fixture_schema import create_tables

_DID = 7771
_CID = 91
_PID = 5551

_RESULT = {
    "plan_metadata": {"diagnosis_short": "ACL reconstruction", "start_date": "2026-09-01"},
    "phases": [
        {
            "phase_number": 1,
            "phase_name": "Protect",
            "goal": "Protect the graft",
            # Explicit synthetic complete cadence, never a production default.
            "exercises": [{"name": "Seated knee extension", "sets": 3, "reps": 12, "days_per_week": 5}],
        }
    ],
    "verdict": "proceed",
    # Every generation's result carries a unique completion instant and a unique
    # evidence-ledger UUID (see worker._outcome_to_result), which is what makes
    # "this plan was written from THIS job's result" decidable at all.
    "__meta": {
        "completed_at": "2026-09-01T10:00:00.123456+00:00",
        "evidence_ledger_id": "f0f0f0f0-0000-4000-8000-000000000001",
        "verdict": "proceed",
    },
}


@pytest.fixture
def db():
    create_tables(
        engine,
        [
            Clinic.__table__,
            User.__table__,
            Patient.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            PlanGenerationEpisode.__table__,
            RehabPlan.__table__,
        ],
    )
    session = SessionLocal()
    _purge(session)
    session.add(Clinic(id=_CID, name="Approval recovery test", slug="approval-recovery-test"))
    session.add(User(id=_DID, role="doctor"))
    session.flush()
    session.add(Patient(id=_PID, clinic_id=_CID))
    session.commit()
    try:
        yield session
    finally:
        session.rollback()
        _purge(session)
        # Every patient a test seeded in this clinic (_seed_job seeds the ones it names).
        session.query(Patient).filter(Patient.clinic_id == _CID).delete(synchronize_session=False)
        session.query(User).filter(User.id == _DID).delete(synchronize_session=False)
        session.query(Clinic).filter(Clinic.id == _CID).delete(synchronize_session=False)
        session.commit()
        session.close()


def _purge(session) -> None:
    session.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id.like("appr-%")).delete(
        synchronize_session=False
    )
    session.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete(
        synchronize_session=False
    )
    session.query(RehabPlan).filter(RehabPlan.doctor_id == _DID).delete(synchronize_session=False)
    session.commit()


def _seed_job(
    db,
    job_id: str,
    *,
    claim_age_s: int | None,
    result=None,
    patient_id: int = _PID,
) -> None:
    """A job parked in `approving`, with the audit event its claim wrote.

    `claim_age_s is None` seeds a row with no `approval_claimed` event at all --
    the pre-event-ledger shape, whose claim instant is unknowable.
    """
    now = datetime.now(timezone.utc)
    seed(db, users=[_DID], patients=[(patient_id, _CID)])
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=_DID,
            clinic_id=_CID,
            patient_id=patient_id,
            request_payload={"patient_id": patient_id},
            request_hash=f"h-{job_id}",
            status="approving",
            progress_step="done",
            result_json=copy.deepcopy(_RESULT if result is None else result),
            verdict="proceed",
            created_at=now - timedelta(days=1),
            completed_at=now - timedelta(days=1),
        )
    )
    if claim_age_s is not None:
        db.add(
            PlanGenerationEvent(
                job_id=job_id,
                from_state="succeeded",
                to_state="approving",
                event_type="approval_claimed",
                at=now - timedelta(seconds=claim_age_s),
            )
        )
    db.commit()


def _commit_plan(db, *, result=None, patient_id: int = _PID) -> int:
    """The plan row `write_approved_plan` commits before `mark_approved` runs."""
    plan = RehabPlan(
        patient_id=patient_id,
        doctor_id=_DID,
        clinic_id=_CID,
        diagnosis="ACL reconstruction",
        diagnosis_hash="0" * 64,
        is_approved=True,
        is_current_version=False,
        status="approved",
        ai_provider="claude_v2",
        engine_version="v2",
        output_language="en",
        ai_raw_response=copy.deepcopy(_RESULT if result is None else result),
        created_at=datetime.now(timezone.utc),
    )
    db.add(plan)
    db.commit()
    return int(plan.id)


class _RefusingWriter:
    """A PlanWriter that fails the test if approval tries to write again."""

    async def write_approved_plan(self, **kwargs):  # pragma: no cover - guard
        raise AssertionError("the plan was already committed; it must not be rewritten")


class _RecordingWriter:
    def __init__(self, plan_id: int, patient_id: int = _PID):
        self.calls = 0
        self._plan_id = plan_id
        self._patient_id = patient_id

    async def write_approved_plan(self, **kwargs):
        self.calls += 1

        class _W:
            plan_id = self._plan_id
            patient_id = self._patient_id
            phase_count = 1
            exercise_count = 0
            medication_count = 0
            daily_task_count = 0
            output_language = "en"

        return _W()


async def _approve(db, job_id: str, writer) -> None:
    jobs = SqlJobRepo(db)
    reviewed = await jobs.get(job_id=job_id, doctor_id=_DID, clinic_id=_CID)
    assert reviewed is not None
    # The review screen names the master revision it displayed (none for a job
    # without a current contract, which the release gate then refuses).
    contract = active_contract(reviewed.result or {})
    await ApprovePlanUseCase(jobs, writer).execute(
        ApprovalDecision(
            kind=ApprovalDecisionKind.APPROVE,
            job_id=job_id,
            doctor_id=_DID,
            clinic_id=_CID,
            expected_edit_count=reviewed.edit_count,
            expected_master_revision=contract[0]["revision"] if contract else None,
        )
    )


async def _reject(db, job_id: str) -> None:
    await RejectPlanUseCase(SqlJobRepo(db)).execute(
        ApprovalDecision(
            kind=ApprovalDecisionKind.REJECT,
            job_id=job_id,
            doctor_id=_DID,
            clinic_id=_CID,
            note="not suitable",
        )
    )


def _orphan_plan_count(db) -> int:
    """Committed plans that no job row points at — the invariant this fixes."""
    claimed = db.query(PlanGenerationJob.plan_id).filter(PlanGenerationJob.plan_id.isnot(None))
    return (
        db.query(RehabPlan)
        .filter(RehabPlan.doctor_id == _DID, RehabPlan.id.notin_(claimed))
        .count()
    )


async def test_crashed_approval_that_committed_its_plan_is_completed_forward(db):
    plan_id = _commit_plan(db)
    _seed_job(db, "appr-forward", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60)

    # Reproduction: the doctor is stuck in both directions, and startup orphan
    # recovery does not help, because `approving` is not an orphan status.
    with pytest.raises(JobNotApprovable):
        await _approve(db, "appr-forward", _RefusingWriter())
    with pytest.raises(JobNotApprovable):
        await _reject(db, "appr-forward")
    recover_orphaned_jobs(db)
    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-forward").status == "approving"
    assert _orphan_plan_count(db) == 1

    result = recover_stuck_approvals(db)

    assert result.completed == ["appr-forward"]
    assert result.released == []
    db.expire_all()
    row = db.get(PlanGenerationJob, "appr-forward")
    assert row.status == "approved"
    # Forward onto the plan that ACTUALLY exists — not a new one.
    assert row.plan_id == plan_id
    assert row.approved_by_id == _DID
    assert row.approved_at is not None
    assert _orphan_plan_count(db) == 0
    # Exactly one plan: recovery must never cause a second clinical write.
    assert db.query(RehabPlan).filter(RehabPlan.doctor_id == _DID).count() == 1
    # §22.2: a recovery-driven state change carries a durable audit event.
    assert (
        db.query(PlanGenerationEvent)
        .filter(
            PlanGenerationEvent.job_id == "appr-forward",
            PlanGenerationEvent.to_state == "approved",
        )
        .count()
        == 1
    )


async def test_a_plan_stored_the_way_this_build_writes_it_is_adopted(db):
    """P1-T15 stores the result without its signed artifact, and a three-layer
    approval adds its delivery block to the same row in the same transaction.
    A byte-for-byte match against the job's result could never succeed, so the
    claim was released and the doctor's next approve wrote a second plan
    (review M4)."""
    from app.features.plan_generation.infrastructure.plan_writer import (
        DELIVERY_APPROVAL_KEY,
        _without_artifact,
    )

    result = copy.deepcopy(_RESULT)
    result["__meta"]["artifact"] = {"artifact_signature": "a" * 64}
    stored = {**_without_artifact(result), DELIVERY_APPROVAL_KEY: {"verdict": "proceed"}}
    plan_id = _commit_plan(db, result=stored)
    _seed_job(db, "appr-stored", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60, result=result)

    outcome = recover_stuck_approvals(db)

    assert outcome.completed == ["appr-stored"] and outcome.released == []
    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-stored").plan_id == plan_id


async def test_crashed_approval_with_no_plan_is_released_so_the_doctor_can_act(db):
    # This job is approved for real below, so it carries what release requires:
    # a clinical master and four READY presentations (synthetic markers).
    _seed_job(db, "appr-back", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60,
              result=current_presentations(_RESULT))

    with pytest.raises(JobNotApprovable):
        await _approve(db, "appr-back", _RefusingWriter())
    with pytest.raises(JobNotApprovable):
        await _reject(db, "appr-back")

    result = recover_stuck_approvals(db)

    assert result.released == ["appr-back"]
    assert result.completed == []
    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-back").status == "succeeded"
    assert db.get(PlanGenerationJob, "appr-back").plan_id is None

    # The doctor can now actually approve: the claim, the write and the mark
    # all run for real against the recovered row.
    seed(db, plans=[(4242, _PID, _CID)]); db.commit()  # the plan the writer reports
    writer = _RecordingWriter(plan_id=4242)
    await _approve(db, "appr-back", writer)
    assert writer.calls == 1
    db.expire_all()
    row = db.get(PlanGenerationJob, "appr-back")
    assert row.status == "approved"
    assert row.plan_id == 4242


async def test_released_claim_can_also_be_rejected(db):
    _seed_job(db, "appr-reject", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60)

    recover_stuck_approvals(db)
    await _reject(db, "appr-reject")

    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-reject").status == "rejected"


async def test_a_live_approval_claim_is_never_swept(db):
    """A claim young enough to belong to an in-flight request is left alone.

    Sweeping one would race the request that holds it, and the backward branch
    would re-open a row whose plan write is about to commit.
    """
    _seed_job(db, "appr-live", claim_age_s=5)

    result = recover_stuck_approvals(db)

    assert result.completed == [] and result.released == []
    assert result.left_alive == ["appr-live"]
    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-live").status == "approving"


async def test_an_undatable_claim_is_left_alone_rather_than_guessed(db):
    """No `approval_claimed` event means the claim instant is unknown.

    Acting on a claim whose age cannot be established could sweep a live
    request; leaving it is the same state the row is already in.
    """
    _seed_job(db, "appr-nodate", claim_age_s=None)

    result = recover_stuck_approvals(db)

    assert result.undatable == ["appr-nodate"]
    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-nodate").status == "approving"


async def test_recovery_never_requeues_or_fails_an_approving_job(db):
    """The generation is already paid for and its result is on the row.

    Re-queueing would buy a second frontier-tier generation for one clinical
    request; failing it would throw away a plan the doctor may still approve.
    """
    _seed_job(db, "appr-noqueue", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60)

    recover_orphaned_jobs(db)
    recover_stuck_approvals(db)

    db.expire_all()
    row = db.get(PlanGenerationJob, "appr-noqueue")
    assert row.status not in ("queued", "running", "failed")
    assert row.error_code is None
    assert row.result_json is not None


async def test_forward_resolution_never_adopts_another_jobs_plan(db):
    """Only a plan carrying THIS job's exact result can complete THIS job.

    A same-patient, same-doctor plan written from a different generation is not
    evidence that this approval committed, and pointing the job at it would
    hand the doctor another generation's plan.
    """
    other = copy.deepcopy(_RESULT)
    other["__meta"]["evidence_ledger_id"] = "f0f0f0f0-0000-4000-8000-000000000002"
    other["__meta"]["completed_at"] = "2026-09-01T11:30:00.999999+00:00"
    foreign_plan_id = _commit_plan(db, result=other)
    _seed_job(db, "appr-foreign", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60)

    result = recover_stuck_approvals(db)

    assert result.released == ["appr-foreign"]
    db.expire_all()
    row = db.get(PlanGenerationJob, "appr-foreign")
    assert row.status == "succeeded"
    assert row.plan_id != foreign_plan_id
    assert row.plan_id is None


async def test_forward_resolution_never_steals_a_plan_another_job_owns(db):
    """A plan already claimed by an approved job is off-limits, whatever it holds."""
    plan_id = _commit_plan(db)
    db.add(
        PlanGenerationJob(
            id="appr-owner",
            doctor_id=_DID,
            clinic_id=_CID,
            patient_id=_PID,
            request_payload={"patient_id": _PID},
            request_hash="h-owner",
            status="approved",
            plan_id=plan_id,
            approved_at=datetime.now(timezone.utc),
            approved_by_id=_DID,
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    _seed_job(db, "appr-thief", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60)

    result = recover_stuck_approvals(db)

    assert result.released == ["appr-thief"]
    db.expire_all()
    assert db.get(PlanGenerationJob, "appr-thief").plan_id is None
    assert db.get(PlanGenerationJob, "appr-owner").plan_id == plan_id


async def test_sweep_is_idempotent(db):
    _commit_plan(db)
    _seed_job(db, "appr-idem", claim_age_s=APPROVAL_CLAIM_STALE_SECONDS + 60)

    first = recover_stuck_approvals(db)
    second = recover_stuck_approvals(db)

    assert first.completed == ["appr-idem"]
    assert second.completed == [] and second.released == []
