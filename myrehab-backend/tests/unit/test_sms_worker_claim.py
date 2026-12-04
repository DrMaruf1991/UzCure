"""process_sms_job atomic-claim behavior.

The in-container background worker (start.sh) polls the DB and hands each due
job id to process_sms_job. These tests pin the claim semantics that make that
safe: a queued+due job is delivered exactly once, a second call on the same job
does NOT re-send, and a not-yet-due job is left untouched.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.db.database import SessionLocal, engine
from app.models.sms_job import SMSJob
from app.workers import sms_worker
from tests.fixture_schema import create_tables


@pytest.fixture(autouse=True)
def _ensure_schema():
    # Create ONLY the sms_jobs table. A full Base.metadata.create_all would try to
    # build Postgres-only tables (e.g. eb_evidence_store's ARRAY column) that the
    # SQLite test engine cannot compile. checkfirst makes this a no-op on the
    # Postgres harness, where the schema already exists.
    create_tables(engine, SMSJob)
    yield


def _make_job(**overrides) -> int:
    db = SessionLocal()
    try:
        job = SMSJob(
            phone="+998901234567",
            message="Your code is 123456",
            status="queued",
            attempts=0,
            max_attempts=3,
            next_retry_at=datetime.now(timezone.utc),
        )
        for key, value in overrides.items():
            setattr(job, key, value)
        db.add(job)
        db.commit()
        db.refresh(job)
        return int(job.id)
    finally:
        db.close()


def _get(job_id: int) -> SMSJob:
    db = SessionLocal()
    try:
        return db.query(SMSJob).filter(SMSJob.id == job_id).first()
    finally:
        db.close()


def test_due_job_sent_once(monkeypatch):
    job_id = _make_job()
    send = AsyncMock(return_value={"success": True, "request_id": "smsid-1"})
    monkeypatch.setattr(sms_worker.sms_service, "send_sms", send)

    sms_worker.process_sms_job(job_id)

    assert send.call_count == 1
    job = _get(job_id)
    assert job.status == "sent"
    assert job.attempts == 1
    assert job.provider_request_id == "smsid-1"


def test_second_call_does_not_resend(monkeypatch):
    """A duplicate delivery attempt (e.g. two instances) must not send twice."""
    job_id = _make_job()
    send = AsyncMock(return_value={"success": True, "request_id": "smsid-1"})
    monkeypatch.setattr(sms_worker.sms_service, "send_sms", send)

    sms_worker.process_sms_job(job_id)  # claims + sends -> 'sent'
    sms_worker.process_sms_job(job_id)  # already 'sent' -> no-op

    assert send.call_count == 1
    assert _get(job_id).status == "sent"


def test_not_due_job_is_skipped(monkeypatch):
    """A queued job whose next_retry_at is in the future is not claimed."""
    future = datetime.now(timezone.utc) + timedelta(minutes=10)
    job_id = _make_job(next_retry_at=future)
    send = AsyncMock(return_value={"success": True, "request_id": "smsid-1"})
    monkeypatch.setattr(sms_worker.sms_service, "send_sms", send)

    sms_worker.process_sms_job(job_id)

    assert send.call_count == 0
    job = _get(job_id)
    assert job.status == "queued"
    assert job.attempts == 0


def test_redis_client_none_when_not_configured(monkeypatch):
    """P2-T11 fix round 1: no REDIS_URL means never dialling at all, unlike a
    configured-but-unreachable Redis, which is dialled and then fails."""
    monkeypatch.delenv("REDIS_URL", raising=False)
    fake_redis = MagicMock()
    monkeypatch.setattr(sms_worker, "redis", fake_redis)

    assert sms_worker._redis_client() is None
    fake_redis.from_url.assert_not_called()


def test_redis_client_none_when_unreachable(monkeypatch):
    """from_url is lazy; an unreachable Redis must yield None (DB-poll), not a
    client that later errors on every command."""
    # CONFIGURED but unreachable, distinct from not configured at all
    # (P2-T11 fix round 1) -- exercise the dial-and-fail path, not the guard.
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    fake_client = MagicMock()
    fake_client.ping.side_effect = Exception("Error -2 connecting to redis:6379")
    fake_redis = MagicMock()
    fake_redis.from_url.return_value = fake_client
    monkeypatch.setattr(sms_worker, "redis", fake_redis)

    assert sms_worker._redis_client() is None


def test_redis_client_returned_when_reachable(monkeypatch):
    # A reachable Redis is necessarily a CONFIGURED one (P2-T11 fix round 1
    # skips the dial entirely when REDIS_URL is unset).
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    fake_client = MagicMock()
    fake_client.ping.return_value = True
    fake_redis = MagicMock()
    fake_redis.from_url.return_value = fake_client
    monkeypatch.setattr(sms_worker, "redis", fake_redis)

    assert sms_worker._redis_client() is fake_client
    fake_client.ping.assert_called_once()


def test_failed_send_requeues_with_incremented_attempt(monkeypatch):
    job_id = _make_job()
    send = AsyncMock(return_value={"success": False, "error": "boom"})
    monkeypatch.setattr(sms_worker.sms_service, "send_sms", send)

    sms_worker.process_sms_job(job_id)

    assert send.call_count == 1
    job = _get(job_id)
    assert job.status == "queued"  # retried, not dead-lettered (attempt 1 < 3)
    assert job.attempts == 1
    assert job.last_error == "boom"
