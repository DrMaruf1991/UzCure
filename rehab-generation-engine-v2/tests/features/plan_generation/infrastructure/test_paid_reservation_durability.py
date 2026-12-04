"""Provider-free failures at actual PostgreSQL reservation/receipt boundaries."""
# ruff: noqa: F401,F811
import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

import app.db.database as database
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider, ClaimNotCurrentError
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_generation_request_receipts import (
    _seed_fk_targets, _pg_truncate_between_tests, db_session, pytestmark,
)
from tests.unit.test_candidate_durable_recovery import request, response
from tests.support import reached


@pytest.fixture
def lifecycle(db_session, monkeypatch):
    factory = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    job = "paid-fault-" + uuid.uuid4().hex[:20]
    with factory() as db:
        db.add(PlanGenerationJob(id=job, doctor_id=7, clinic_id=1, patient_id=1,
            request_payload={}, request_hash=job, status="running", worker_id=get_worker_id(),
            attempt_count=1, started_at=datetime.now(timezone.utc)))
        db.commit()
    call_ledger.begin(job, 1)
    yield job, factory
    call_ledger._CONTEXT.set(None)
    with factory() as db:
        db.query(PlanGenerationCall).filter_by(job_id=job).delete()
        db.commit()


def checkpoint(job):
    return SqlCandidateCheckpoint(subject={"job_id":job,"patient_id":1,"doctor_id":7,"clinic_id":1},
                                  policy_hash="isolated-fixture", worker_id=get_worker_id())


class ProviderFixture:
    def __init__(self): self.calls = 0
    async def call_with_tool(self, req):
        self.calls += 1
        return response()


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", [1, 6])
async def test_commit_ack_loss_does_not_duplicate_a_paid_call_reservation(lifecycle, monkeypatch, cap):
    job, factory = lifecycle
    call_ledger.begin(job, 1, physical_call_cap=cap)
    armed = [True]
    class AckLostSession(Session):
        def commit(self):
            trigger = armed[0] and any(isinstance(row, PlanGenerationCall) for row in self.new)
            super().commit()
            if trigger:
                armed[0] = False
                raise OperationalError(None, None, Exception("injected committed acknowledgement loss"), connection_invalidated=True)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=factory.kw["bind"], class_=AckLostSession))
    leaf = ProviderFixture()
    await RecordingLLMProvider(leaf).call_with_tool(request())
    with factory() as db:
        rows = db.query(PlanGenerationCall).filter_by(job_id=job).all()
        assert leaf.calls == 1
        assert len(rows) == 1, "one dispatch acquired duplicate reservations after commit acknowledgement loss"
        assert rows[0].outcome == "completed"


@pytest.mark.asyncio
async def test_late_paid_response_is_retained_without_allowing_displaced_checkpoint_writes(lifecycle):
    job, factory = lifecycle
    entered, release = asyncio.Event(), asyncio.Event()
    class Delayed(ProviderFixture):
        async def call_with_tool(self, req):
            self.calls += 1
            entered.set()
            await release.wait()
            return response()
    leaf = Delayed()
    old = asyncio.create_task(CandidateRecoveryProvider(RecordingLLMProvider(leaf), checkpoint(job)).call_with_tool(request()))
    await reached(entered, old)
    with factory() as db:
        db.execute(text("UPDATE plan_generation_jobs SET attempt_count=2 WHERE id=:job"), {"job":job})
        db.commit()
    release.set()
    with pytest.raises(ClaimNotCurrentError): await old
    call_ledger.begin(job, 2)
    with factory() as db:
        row = db.query(PlanGenerationCall).filter_by(job_id=job).one()
        assert row.outcome == "completed", "claim fencing discarded its own known paid receipt"
        assert (row.input_tokens, row.output_tokens) == (100, 50)
        document = db.get(PlanGenerationJob, job).candidate_checkpoint_json
    pending = next(v for k,v in document["entries"].items() if k.startswith("llm:"))
    assert pending["state"] == "pending", "displaced checkpoint write must remain forbidden"
    confirmed = await checkpoint(job).reconcile(pending)
    assert confirmed is not None
    replayed = await checkpoint(job).response(confirmed)
    assert replayed.replayed and leaf.calls == 1


@pytest.mark.asyncio
async def test_receipt_capability_cannot_overwrite_or_cross_attempt_identity(lifecycle):
    job, factory = lifecycle
    recorder = RecordingLLMProvider(object())
    token = uuid.uuid4().hex
    req = request()
    row_id = await recorder._insert_pending(call_ledger.current(), 0, req.generation_stage,
        call_ledger.prompt_sha(req), req, reservation_token=token)
    call_ledger.begin(job, 2)
    await recorder._finalise(row_id,"completed",{"input_tokens":999},None,1,response(),reservation_token=token)
    call_ledger.begin(job, 1)
    await recorder._finalise(row_id,"completed",{"input_tokens":999},None,1,response(),reservation_token=uuid.uuid4().hex)
    with factory() as db: assert db.get(PlanGenerationCall,row_id).outcome == "pending"
    await recorder._finalise(row_id,"completed",{"input_tokens":100},None,1,response(),reservation_token=token)
    await recorder._finalise(row_id,"completed",{"input_tokens":999},None,1,response(),reservation_token=token)
    with factory() as db:
        row = db.get(PlanGenerationCall,row_id)
        assert row.outcome == "completed" and row.input_tokens == 100


@pytest.mark.asyncio
async def test_same_reservation_identity_cannot_be_reused_for_different_request(lifecycle):
    recorder = RecordingLLMProvider(object())
    token = uuid.uuid4().hex
    req = request()
    args = (call_ledger.current(), 0, req.generation_stage, call_ledger.prompt_sha(req), req)
    first = await recorder._insert_pending(*args,reservation_token=token)
    assert await recorder._insert_pending(*args,reservation_token=token) == first
    with pytest.raises(ClaimNotCurrentError):
        await recorder._insert_pending(call_ledger.current(), 0, req.generation_stage,
            "another-prompt", req, reservation_token=token)
