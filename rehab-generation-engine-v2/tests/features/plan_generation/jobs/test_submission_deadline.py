"""Submission clock regressions: no network, real repository state transitions."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs import ai_service_wait, worker
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables

# The submission clock is the `now_utc` fixture (tests/conftest.py): read when each test runs, once,
# never at import. Collection precedes execution by minutes in the complete suite.


def seed(factory, now, *, status="queued", expired=True):
    with factory() as db:
        row = PlanGenerationJob(id="deadline-job", doctor_id=7, clinic_id=11,
            request_payload={}, request_hash="deadline-hash", status=status,
            worker_id="owner" if status == "running" else None,
            created_at=now - timedelta(seconds=300 if expired else 1))
        if hasattr(PlanGenerationJob, "generation_deadline_at"):
            row.generation_deadline_at = now + timedelta(seconds=-10 if expired else 200)
        db.add(row)
        db.commit()


async def test_expired_queued_job_cannot_be_claimed(factory, now_utc):
    seed(factory, now_utc)
    with factory() as db:
        assert not await SqlJobRepo(db).mark_running(job_id="deadline-job", worker_id="owner")
        row = db.get(PlanGenerationJob, "deadline-job")
        assert (row.status, row.error_code) == ("failed", "GENERATION_DEADLINE_EXPIRED")


async def test_expired_success_is_not_a_plan_or_a_completion_notice(factory, monkeypatch, now_utc):
    seed(factory, now_utc, status="running")
    from app.services import generation_notifications
    notices = []
    monkeypatch.setattr(generation_notifications, "queue_completion_notices", lambda *a, **k: notices.append(k))
    with factory() as db:
        assert not await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="owner", result={"x": 1})
        row = db.get(PlanGenerationJob, "deadline-job")
        assert row.status == "failed"
        assert row.result_json is None
    assert notices == []


@pytest.mark.parametrize("code", ["PROVIDER_TIMEOUT", "JOB_VERSION_UNSUPPORTED", "CONTRACT_CHANGED"])
def test_expired_transient_and_operator_holds_are_terminal(factory, code, now_utc):
    seed(factory, now_utc, status="running")
    with factory() as db:
        assert ai_service_wait.move_to_waiting(db, job_id="deadline-job", code=code)
        row = db.get(PlanGenerationJob, "deadline-job")
        assert (row.status, row.error_code) == ("failed", "GENERATION_DEADLINE_EXPIRED")


def test_expired_queue_is_settled_without_claim_or_backoff(factory, monkeypatch, now_utc):
    seed(factory, now_utc)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    assert worker._queued_jobs() == []
    with factory() as db:
        assert db.get(PlanGenerationJob, "deadline-job").status == "failed"


def test_absolute_deadline_does_not_refresh_on_restart(now_utc):
    end = now_utc + timedelta(seconds=150)
    fn = getattr(dispatch_budget, "submission_deadline_monotonic", None)
    assert callable(fn), "worker needs immutable absolute submission deadline conversion"
    assert fn(end, now=now_utc, monotonic_now=100) == 250
    assert fn(end, now=now_utc + timedelta(seconds=70), monotonic_now=10) == 90
    assert fn(end, now=now_utc + timedelta(seconds=170), monotonic_now=100) == 80


async def test_admission_stamps_before_snapshot_and_does_not_hash_deadline(monkeypatch, now_utc):
    from app.features.plan_generation.infrastructure import request_receipts as receipts
    clock = [now_utc]
    class Clock:
        @classmethod
        def now(cls, tz=None):
            return clock[0]
    monkeypatch.setattr(receipts, "datetime", Clock, raising=False)
    monkeypatch.setattr(receipts, "_lock", lambda *a, **k: None)
    monkeypatch.setattr(receipts, "_patient_in_flight", lambda *a, **k: None)
    monkeypatch.setattr(receipts, "unresolved_request_job", lambda *a, **k: None)
    class Repo:
        def __init__(self, *a, **k): pass
        async def create(self, **kw):
            saved.update(kw)
            return SimpleNamespace(job_id="saved", status="queued")
    saved = {}
    monkeypatch.setattr(receipts, "SqlJobRepo", Repo)
    db = MagicMock()
    db.query.return_value.filter_by.return_value.filter.return_value.first.return_value = None
    async def prepare():
        clock[0] += timedelta(seconds=80)
        return {"doctor_id": 7, "clinic_id": 11}, "semantic-hash-before-deadline"
    await receipts.enqueue_submission(db, doctor_id=7, clinic_id=11, idempotency_key=None,
        client_request_hash="client", prepare_payload=prepare, regenerate=True)
    assert saved["request_hash"] == "semantic-hash-before-deadline"
    assert saved["request_payload"].get("generation_deadline_at") == (now_utc + timedelta(seconds=dispatch_budget.GENERATION_DEADLINE_SECONDS)).isoformat()

async def test_normal_claim_and_success_remain_possible(factory, monkeypatch, now_utc):
    seed(factory, now_utc, expired=False)
    from app.services import generation_notifications
    notices = []
    monkeypatch.setattr(generation_notifications, "queue_completion_notices", lambda *a, **k: notices.append(k))
    with factory() as db:
        repo = SqlJobRepo(db)
        assert await repo.mark_running(job_id="deadline-job", worker_id="owner")
        assert await repo.mark_succeeded(job_id="deadline-job", worker_id="owner", result={"x": 1})
    assert len(notices) == 1


async def test_expiration_during_finalization_rolls_back_result_and_notice(factory, monkeypatch, now_utc):
    from app.features.plan_generation.infrastructure import job_deadline
    from app.services import generation_notifications
    seed(factory, now_utc, status="running", expired=False)
    clock = [now_utc]
    class Clock:
        @classmethod
        def now(cls, tz=None): return clock[0]
    monkeypatch.setattr(job_deadline, "datetime", Clock)
    def finalization(*a, **k):
        clock[0] += timedelta(seconds=300)
    monkeypatch.setattr(generation_notifications, "queue_completion_notices", finalization)
    with factory() as db:
        assert not await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="owner", result={"x": 1})
        row = db.get(PlanGenerationJob, "deadline-job")
        assert row.status == "failed"
        assert row.result_json is None
        from app.models.plan_generation_event import PlanGenerationEvent
        assert not db.query(PlanGenerationEvent).filter_by(event_type="result_persisted").all()


async def test_expiry_cannot_fence_out_other_owner_or_revive_cancelled(factory, now_utc):
    seed(factory, now_utc, status="running")
    with factory() as db:
        assert not await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="other", result={})
        assert db.get(PlanGenerationJob, "deadline-job").status == "running"
        db.query(PlanGenerationJob).filter_by(id="deadline-job").update({"status": "cancelled"})
        db.commit()
        assert not await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="owner", result={})
        assert db.get(PlanGenerationJob, "deadline-job").status == "cancelled"


def test_expiry_preserves_checkpoint_and_reads_no_clinical_columns(factory, now_utc):
    from sqlalchemy import event
    from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs
    seed(factory, now_utc)
    with factory() as db:
        row = db.get(PlanGenerationJob, "deadline-job")
        row.candidate_checkpoint_json = {"identity": {"v": 1}, "entries": {"llm:assess:x": {"state": "completed", "body": {"paid": "retained"}}}}
        db.commit()
        sql = []
        engine = db.get_bind()
        def capture(conn, cursor, statement, parameters, context, executemany): sql.append(statement.lower())
        event.listen(engine, "before_cursor_execute", capture)
        try:
            assert expire_due_jobs(db) == ["deadline-job"]
            db.commit()
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        reads = [s for s in sql if s.lstrip().startswith("select")]
        assert all("request_payload" not in s and "result_json" not in s and "checkpoint" not in s for s in reads)
        db.expire_all()
        assert db.get(PlanGenerationJob, "deadline-job").candidate_checkpoint_json["entries"]["llm:assess:x"]["body"] == {"paid": "retained"}


def test_public_expiry_is_technical_and_not_retryable():
    from app.services.generation_episode import public_failure
    assert public_failure("failed", "GENERATION_DEADLINE_EXPIRED") == ("technical", False)


async def test_expired_manual_retry_cannot_extend_job(factory, now_utc):
    seed(factory, now_utc, status="failed")
    with factory() as db:
        before = db.get(PlanGenerationJob, "deadline-job").generation_deadline_at
        assert await SqlJobRepo(db).requeue_for_manual_retry(job_id="deadline-job", doctor_id=7, clinic_id=11, max_manual_retries=2) == "not_retryable"
        assert db.get(PlanGenerationJob, "deadline-job").generation_deadline_at == before


async def test_worker_uses_durable_stamp_not_supplied_future_payload(factory, monkeypatch, now_utc):
    seed(factory, now_utc)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    called = []
    async def no_run(**kw): called.append(kw)
    monkeypatch.setattr(worker, "_run_job_inner", no_run)
    await worker._run_job(job_id="deadline-job", payload={"generation_deadline_at": (now_utc + timedelta(days=1)).isoformat()})
    assert not called
    with factory() as db:
        assert db.get(PlanGenerationJob, "deadline-job").error_code == "GENERATION_DEADLINE_EXPIRED"


async def test_preparation_timeout_is_not_accepted_or_dispatched(monkeypatch):
    import asyncio
    from app.features.plan_generation.infrastructure import request_receipts as receipts
    from app.features.plan_generation.domain.errors import DomainError
    monkeypatch.setattr(dispatch_budget, "generation_deadline_seconds", lambda: 0.01)
    monkeypatch.setattr(receipts, "_lock", lambda *a, **k: None)
    created = []
    class Repo:
        def __init__(self, *a, **k): pass
        async def create(self, **kw): created.append(kw)
    monkeypatch.setattr(receipts, "SqlJobRepo", Repo)
    async def prepare():
        await asyncio.Event().wait()
    db = MagicMock()
    with pytest.raises(DomainError) as caught:
        await receipts.enqueue_submission(db, doctor_id=7, clinic_id=11, idempotency_key=None,
            client_request_hash="client", prepare_payload=prepare, regenerate=True)
    assert caught.value.code == "GENERATION_DEADLINE_EXPIRED"
    assert created == []
    db.rollback.assert_called_once()


async def test_full_offline_worker_finishes_within_original_submission_clock(monkeypatch, tmp_path):
    from tests.features.plan_generation.jobs.test_an_ai_service_outage_waits_and_resumes import wire, seed as seed_case, state, attempt
    db, leaf, clock = wire(monkeypatch, tmp_path)
    seed_case(db.factory, "submission-clock-normal")
    await attempt("submission-clock-normal")
    snapshot = state(db.factory, "submission-clock-normal")
    assert snapshot.status == "succeeded", (snapshot.error, snapshot.events)
    assert len(leaf.answered) >= 3


def test_admission_timeout_is_a_typed_non_202_http_response():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.features.plan_generation.api.exception_handlers import register
    from app.features.plan_generation.domain.errors import GenerationDeadlineExpired
    app = FastAPI()
    register(app)
    @app.post("/submit")
    async def submit():
        raise GenerationDeadlineExpired("Submission time limit expired.")
    with TestClient(app) as client:
        response = client.post("/submit")
    assert response.status_code == 408
    assert response.json()["code"] == "GENERATION_DEADLINE_EXPIRED"


def test_shared_clock_does_not_charge_a_second_finalization_reserve(monkeypatch):
    from dataclasses import dataclass
    @dataclass
    class Request:
        deadline_s: float = 300.0
        generation_stage: str = "verify_complete_artifact"
        generation_deadline_monotonic: float = 240.0
        job_deadline_monotonic: float = 240.0
    clock = [100.0]
    monkeypatch.setattr(dispatch_budget, "monotonic", lambda: clock[0])
    request = dispatch_budget.bind_to_generation_deadline(Request())
    assert request.deadline_s == 135.0
    clock[0] += 0.1  # checkpoint/local work between clipping and physical guard
    dispatch_budget.assert_dispatch_budget(request)
    clock[0] = 241.0
    with pytest.raises(dispatch_budget.CandidateJobBudgetBoundary):
        dispatch_budget.assert_dispatch_budget(request)


async def test_transport_receipt_replays_original_deadline_without_preparation(factory, now_utc):
    from app.features.plan_generation.infrastructure.request_receipts import enqueue_submission, key_digest
    from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
    seed(factory, now_utc, expired=False)
    with factory() as db:
        create_tables(db.get_bind(), PlanGenerationRequestReceipt)
        row = db.get(PlanGenerationJob, "deadline-job")
        row.patient_id = 1
        original_deadline = row.generation_deadline_at
        db.add(PlanGenerationRequestReceipt(clinic_id=11, doctor_id=7,
            key_sha256=key_digest("transport-replay"), patient_id=1,
            client_request_hash="client", request_hash="deadline-hash", job_id=row.id))
        db.commit()
        async def forbidden():
            raise AssertionError("Replay must not recapture or dispatch")
        replay = await enqueue_submission(db, doctor_id=7, clinic_id=11,
            idempotency_key="transport-replay", client_request_hash="client", prepare_payload=forbidden,
            patient_id=1)
        assert not replay.created
        assert replay.job_id == row.id
        db.expire_all()
        assert db.get(PlanGenerationJob, "deadline-job").generation_deadline_at == original_deadline.replace(tzinfo=None)
        assert db.query(PlanGenerationJob).count() == 1


def test_expiry_reconciles_paid_receipts_after_wait_released_worker(factory, now_utc):
    from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs
    from app.models.plan_generation_call import PlanGenerationCall
    seed(factory, now_utc)
    with factory() as db:
        db.add_all([
            PlanGenerationCall(job_id="deadline-job",stage="assess_patient_context",outcome="completed",
                input_tokens=100,output_tokens=20,estimated_cost_usd=0.01,attempt_no=1),
            PlanGenerationCall(job_id="deadline-job",stage="author_grounded_rehabilitation_plan",outcome="timeout",
                input_tokens=1000,output_tokens=500,estimated_cost_usd=0.7,attempt_no=1,
                provider_observation_json={"usage_basis":"reserved_estimate"}),
        ])
        db.commit()
        assert expire_due_jobs(db,job_id="deadline-job") == ["deadline-job"]
        db.commit()
        row=db.get(PlanGenerationJob,"deadline-job")
        assert float(row.estimated_cost_usd) == pytest.approx(0.71)
        assert row.input_tokens == 1100
        author=row.stage_usage_json["author_grounded_rehabilitation_plan"]
        assert author["estimated_usage_calls"] == 1
        assert author["usage_is_estimated"] is True
        assert row.result_json is None and row.status == "failed"
        assert expire_due_jobs(db,job_id="deadline-job") == []
        assert float(row.estimated_cost_usd) == pytest.approx(0.71)
