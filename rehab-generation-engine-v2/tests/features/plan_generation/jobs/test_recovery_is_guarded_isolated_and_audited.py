"""Recovery writes only the state it decided on, one bad row stops nothing, and
every terminal failure leaves its audit row (ledger OM-10, OM-11, OM-12).

Driven through the real recovery functions, SqlJobRepo and the real worker over
SQLite. No provider is contacted.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import db_retry
from app.features.plan_generation.jobs import recovery
from app.models.ai_audit_log import AIAuditLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    job_row,
    patch_pipeline,
    real_db,
    seed_job,
)
from tests.features.plan_generation.jobs.test_approving_recovery import (  # noqa: F401
    _seed_job as _seed_approving,
    db as approving_db,
)
from tests.fixture_schema import create_tables


@pytest.fixture
def jobs_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            AiSuggestedExercise.__table__,
            AIAuditLog.__table__,
            PlanGenerationCall.__table__,
        ],
    )
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _job(db, job_id, **kw):
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=3,
            clinic_id=2,
            patient_id=kw.pop("patient_id", sum(map(ord, job_id))),
            request_payload={},
            request_hash=job_id,
            created_at=datetime.now(timezone.utc),
            **kw,
        )
    )
    db.commit()


def _audits(db):
    return [
        (row.input_data or {}).get("failure_code")
        for row in db.query(AIAuditLog).filter(AIAuditLog.action_type == "generation_failed")
    ]


# -- OM-12: _force_fail is a guarded transition ---------------------------------


def test_force_fail_never_overwrites_what_an_owner_did_after_the_requeue(jobs_db):
    _job(jobs_db, "finished", status="succeeded", worker_id="owner:1:aaaa", attempt_count=2)
    _job(jobs_db, "reclaimed", status="running", worker_id="host-B:2:bbbb", attempt_count=2)
    _job(jobs_db, "waiting", status="queued", worker_id=None, attempt_count=1)

    for job_id in ("finished", "reclaimed", "waiting"):
        recovery._force_fail(jobs_db, job_id)
    jobs_db.expire_all()

    assert jobs_db.get(PlanGenerationJob, "finished").status == "succeeded"
    reclaimed = jobs_db.get(PlanGenerationJob, "reclaimed")
    assert (reclaimed.status, reclaimed.worker_id) == ("running", "host-B:2:bbbb")
    assert jobs_db.get(PlanGenerationJob, "waiting").status == "failed"


# -- OM-10: every recovery failure writes its audit row -------------------------


def test_an_exhausted_orphan_and_an_unschedulable_one_wait_and_are_not_failed(jobs_db):
    """OM-10 asked every recovery FAILURE to leave its audit row. Recovery no
    longer fails either job (NEVER-FAIL-TRANSIENT c13, c15): the exhausted
    orphan and the one no worker would take both wait for the AI service, so
    there is no generation_failed row to write and none is written."""
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_STEP

    stale = datetime.now(timezone.utc) - timedelta(hours=1)
    _job(
        jobs_db, "exhausted", status="running", worker_id="dead:1:aaaa", heartbeat_at=stale,
        attempt_count=recovery.MAX_ATTEMPTS,
    )
    _job(
        jobs_db, "orphan", status="running", worker_id="dead:1:aaaa", heartbeat_at=stale,
        attempt_count=1,
    )

    def refuse(job_id, payload):
        raise RuntimeError("no worker")

    result = recovery.recover_orphaned_jobs(jobs_db, schedule=refuse, statuses=("running",))
    assert result.failed == []
    assert sorted(result.waiting) == ["exhausted", "orphan"]
    jobs_db.expire_all()
    for job_id in ("exhausted", "orphan"):
        row = jobs_db.get(PlanGenerationJob, job_id)
        assert (row.status, row.progress_step, row.error_code) == ("queued", WAIT_STEP, None)
    assert _audits(jobs_db) == []


async def test_a_failure_whose_commit_landed_before_its_answer_was_lost_is_won(
    jobs_db, monkeypatch
):
    """mark_failed's first COMMIT landed; the dropped connection lost its answer."""
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    _job(jobs_db, "landed", status="running", worker_id="worker-A", attempt_count=1)
    engine = jobs_db.get_bind()
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))
    commit = engine.dialect.do_commit
    lost = {"answers": 1}

    def its_answer_is_lost(dbapi_connection):
        commit(dbapi_connection)
        if lost["answers"]:
            lost["answers"] -= 1
            raise sqlite3.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(engine.dialect, "do_commit", its_answer_is_lost)
    won = await SqlJobRepo(jobs_db).mark_failed(
        job_id="landed", code="PROVIDER_TIMEOUT", message="timed out", worker_id="worker-A"
    )
    monkeypatch.setattr(engine.dialect, "do_commit", commit)
    jobs_db.expire_all()
    assert lost["answers"] == 0, "no answer was lost; the test proves nothing"
    assert jobs_db.get(PlanGenerationJob, "landed").status == "failed"
    assert won is True, "the worker's own landed failure was read as fenced out"


async def test_a_budget_exhausted_run_waits_instead_of_failing(real_db, monkeypatch):
    from app.features.plan_generation.application.dispatch_budget import (
        CandidateJobBudgetBoundary,
    )
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.features.plan_generation.jobs import worker

    seed_job(real_db.factory, "exhaust")

    async def script(llm, report):
        await report("author_grounded_rehabilitation_plan")
        raise CandidateJobBudgetBoundary("the bounded continuation time has expired")

    async def no_handoff(self, *, job_id):
        return False

    patch_pipeline(monkeypatch, RecordedLeaf(), script)
    monkeypatch.setattr(SqlJobRepo, "requeue_at_budget_boundary", no_handoff)
    await worker._run_job(job_id="exhaust", payload=dict(PAYLOAD))

    # c16: no continuation left is not a failure (NEVER-FAIL-TRANSIENT): the
    # job waits for a fresh attempt, and no failure audit row is written.
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, WAIT_STEP
    from app.models.plan_generation_event import PlanGenerationEvent

    row = job_row(real_db.factory, "exhaust")
    assert (row.status, row.progress_step, row.error_code) == ("queued", WAIT_STEP, None)
    with real_db.factory() as s:
        assert _audits(s) == []
        meta = [
            e.meta for e in s.query(PlanGenerationEvent).filter_by(job_id="exhaust", event_type=WAIT_EVENT)
        ]
    assert [m["code"] for m in meta] == ["CANDIDATE_JOB_BUDGET_EXHAUSTED"]


# -- OM-11: one unreadable approving row stops nothing --------------------------


def test_an_unreadable_approving_row_does_not_stop_another_approvals_recovery(approving_db):
    db = approving_db
    stale = recovery.APPROVAL_CLAIM_STALE_SECONDS + 60
    # Two patients: an approving job holds its patient (v1170), so two
    # approvals in flight are two patients' approvals.
    _seed_approving(db, "appr-unreadable", claim_age_s=stale, patient_id=8801)
    _seed_approving(db, "appr-good", claim_age_s=stale, patient_id=8802)
    db.execute(
        text("UPDATE plan_generation_jobs SET result_json = 'x' WHERE id = 'appr-unreadable'")
    )
    db.commit()
    db.expire_all()

    result = recovery.recover_stuck_approvals(db)

    assert result.released == ["appr-good"]
    assert result.unreadable == ["appr-unreadable"]
    db.expire_all()
    assert (
        db.query(PlanGenerationJob.status).filter(PlanGenerationJob.id == "appr-good").scalar()
        == "succeeded"
    )


def test_a_failing_approval_repair_does_not_silence_the_notice_reconcile(monkeypatch, real_db):
    from app.features.plan_generation.jobs import worker
    from app.services import generation_notifications

    reconciled: list[int] = []

    def broken(db):
        raise ValueError("an approving row this slot cannot read")

    def reconcile(bind):
        reconciled.append(1)
        return {"recovered": 0, "deferred": 0}

    monkeypatch.setattr(recovery, "recover_stuck_approvals", broken)
    monkeypatch.setattr(generation_notifications, "reconcile_completion_notices", reconcile)
    swept = worker._sweep_stuck_jobs()
    assert reconciled == [1], "the completion-notice reconcile never ran"
    assert swept["approvals_completed"] == [] and swept["approvals_released"] == []
