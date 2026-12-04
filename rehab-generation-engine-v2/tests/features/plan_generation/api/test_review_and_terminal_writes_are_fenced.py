"""Named regressions for historical fixes present by content (row HX CG G8, H2-1.4, H2-1.3, D T-17).

- CG G8, premature push after a fenced write: a worker that lost its claim
  still sent "plan awaiting approval", and its dedup key then suppressed the
  real owner's notice. The notice is now queued inside the fenced terminal
  write, only when the UPDATE matched.
- H2-1.4, reap on read: a status poll wrote (requeued a stale job). The poll
  is read-only; recovery belongs to the dispatcher's sweep.
- H2-1.3, approval UPDATE status guard: the claim is a guarded UPDATE on
  status == succeeded, so a second approval, or one of an ended job, claims
  nothing.
- D T-17, approval read before claim: an edit landing between the use case's
  read and its claim is refused by the claim's revision predicate, never
  approved unseen.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind, JobNotApprovable
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api import review_route_harness as harness


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


# ── CG G8 ────────────────────────────────────────────────────────────────


def _running(factory, job_id: str) -> None:
    harness.add_job(factory, job_id=job_id, result=None, status="running", worker_id="owner",
                    progress_step="verify_complete_artifact")


@pytest.mark.parametrize("worker,wins", [("owner", True), ("displaced", False)])
def test_the_completion_notice_is_queued_only_by_the_write_that_won(api, monkeypatch, worker, wins):
    _, factory = api
    _running(factory, "fence-job")
    queued: list[str] = []
    import app.services.generation_notifications as notices

    monkeypatch.setattr(notices, "queue_completion_notices", lambda db, *, job_id, **_: queued.append(job_id) or True)
    with factory() as db:
        won = asyncio.run(
            SqlJobRepo(db).mark_succeeded(job_id="fence-job", worker_id=worker, result=harness.plan())
        )
    assert won is wins
    assert queued == (["fence-job"] if wins else [])
    with factory() as db:
        assert db.get(PlanGenerationJob, "fence-job").status == ("succeeded" if wins else "running")


# ── H2-1.4 ───────────────────────────────────────────────────────────────


def test_a_status_poll_of_a_stale_running_job_writes_nothing(api):
    client, factory = api
    _running(factory, "stale-job")
    with factory() as db:
        row = db.get(PlanGenerationJob, "stale-job")
        row.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=2)
        row.started_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()
        before = (row.status, row.worker_id, row.attempt_count, row.updated_at)
        events_before = db.query(PlanGenerationEvent).filter_by(job_id="stale-job").count()
    body = client.get("/api/plans/jobs/stale-job").json()
    assert body["status"] == "running"
    with factory() as db:
        row = db.get(PlanGenerationJob, "stale-job")
        assert (row.status, row.worker_id, row.attempt_count, row.updated_at) == before
        assert db.query(PlanGenerationEvent).filter_by(job_id="stale-job").count() == events_before


# ── H2-1.3 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", ["approved", "approving", "rejected", "running", "failed"])
def test_the_approval_claim_takes_only_a_succeeded_job(api, status):
    _, factory = api
    harness.add_job(factory, job_id="claim-job", result=harness.plan(), status=status)
    with factory() as db:
        assert not asyncio.run(
            SqlJobRepo(db).claim_for_approval(
                job_id="claim-job", doctor_id=harness.DOCTOR_ID, clinic_id=harness.CLINIC_ID, expected_edit_count=0
            )
        )
        assert db.get(PlanGenerationJob, "claim-job").status == status


def test_a_second_claim_of_the_same_job_claims_nothing(api):
    _, factory = api
    harness.add_job(factory, job_id="claim-job", result=harness.plan())
    with factory() as db:
        repo = SqlJobRepo(db, commit_on_write=True)
        args = dict(job_id="claim-job", doctor_id=harness.DOCTOR_ID, clinic_id=harness.CLINIC_ID, expected_edit_count=0)
        assert asyncio.run(repo.claim_for_approval(**args))
        db.commit()
        assert not asyncio.run(repo.claim_for_approval(**args))


# ── D T-17 ───────────────────────────────────────────────────────────────


def test_an_edit_landing_between_the_read_and_the_claim_is_never_approved(api):
    _, factory = api
    harness.add_job(factory, job_id="race-job", result=harness.plan(safety_alerts=[]))
    with factory() as db:
        repo = SqlJobRepo(db, commit_on_write=True)
        real_get = repo.get

        async def read_then_edit_lands(**kwargs):
            snapshot = await real_get(**kwargs)
            # Another tab's edit commits after the use case read revision 0.
            with factory() as other:
                other.get(PlanGenerationJob, "race-job").edit_count = 1
                other.commit()
            return snapshot

        repo.get = read_then_edit_lands  # type: ignore[method-assign]
        writer = harness.RecordingPlanWriter(db)
        # A complete current plan (four presentations of its master), and an
        # approval naming that master as the web app does, so the race fence is
        # the only thing that can refuse this approval.
        from tests.features.plan_generation.api.current_plan_fixture import current_plan
        from app.features.plan_generation.application.presentation_authority import active_contract
        body = current_plan()
        decision = ApprovalDecision(
            job_id="race-job", doctor_id=harness.DOCTOR_ID, clinic_id=harness.CLINIC_ID,
            kind=ApprovalDecisionKind.APPROVE, expected_edit_count=0,
            expected_master_revision=active_contract(body)[0]["revision"],
        )
        with factory() as fix:
            fix.get(PlanGenerationJob, "race-job").result_json = body
            fix.commit()
        with pytest.raises(JobNotApprovable, match="edited after you reviewed"):
            asyncio.run(ApprovePlanUseCase(repo, writer).execute(decision))
    assert harness.RecordingPlanWriter.written == []
    with factory() as db:
        assert db.get(PlanGenerationJob, "race-job").status == "succeeded"
