"""Queueing, recovery and manual retry retain the immutable admission clock."""
from datetime import datetime, timedelta, timezone
import pytest
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.job_deadline import deadline_for_row
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
JOB='submission-clock-test'

def seed(factory, *, age, status='queued'):
    created=datetime.now(timezone.utc)-timedelta(seconds=age)
    with factory() as db:
        db.add(PlanGenerationJob(id=JOB,doctor_id=7,clinic_id=11,request_payload={},request_hash='h',status=status,attempt_count=0,created_at=created))
        db.commit()
    return created

async def test_expired_queue_cannot_start_a_fresh_generation(factory):
    seed(factory,age=600)
    with factory() as db:
        assert await SqlJobRepo(db).mark_running(job_id=JOB) is False
        row=db.get(PlanGenerationJob,JOB)
        assert row.status=='failed' and row.error_code=='GENERATION_DEADLINE_EXPIRED'
        assert row.attempt_count==0

async def test_queue_time_is_charged_without_renewing_at_claim(factory):
    seed(factory,age=100)
    with factory() as db:
        before=deadline_for_row(db.get(PlanGenerationJob,JOB))
        assert await SqlJobRepo(db).mark_running(job_id=JOB) is True
        after=deadline_for_row(db.get(PlanGenerationJob,JOB))
        assert after==before
        from app.features.plan_generation.application.dispatch_budget import GENERATION_DEADLINE_SECONDS
        # Seeded 100 s ago: what remains is the guardrail minus the queue time, never a renewed clock.
        assert 0 < (after-datetime.now(timezone.utc)).total_seconds() < GENERATION_DEADLINE_SECONDS - 99

@pytest.mark.parametrize('event_type',['released_for_shutdown','orphan_readopted'])
async def test_recovery_history_cannot_renew_expired_admission(factory,event_type):
    seed(factory,age=600)
    with factory() as db:
        before=deadline_for_row(db.get(PlanGenerationJob,JOB))
        db.add(PlanGenerationEvent(job_id=JOB,from_state='running',to_state='queued',event_type=event_type,at=datetime.now(timezone.utc)))
        db.commit()
        assert await SqlJobRepo(db).mark_running(job_id=JOB) is False
        assert deadline_for_row(db.get(PlanGenerationJob,JOB))==before

async def test_manual_retry_cannot_renew_expired_admission(factory):
    seed(factory,age=1800,status='failed')
    with factory() as db:
        row=db.get(PlanGenerationJob,JOB); row.error_code='PROVIDER_TIMEOUT';row.attempt_count=1;db.commit()
        before=deadline_for_row(row)
        assert await SqlJobRepo(db).requeue_for_manual_retry(job_id=JOB,doctor_id=7,clinic_id=11,max_manual_retries=2)=='not_retryable'
        assert deadline_for_row(db.get(PlanGenerationJob,JOB))==before
        assert db.get(PlanGenerationJob,JOB).status=='failed'
