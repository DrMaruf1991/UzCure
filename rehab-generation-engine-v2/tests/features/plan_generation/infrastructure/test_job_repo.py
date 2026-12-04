"""SqlJobRepo tests (Steps 73 + 74).

Full lifecycle: create → mark_running → update_progress → mark_succeeded /
mark_failed. Plus tenancy: cross-clinic / cross-doctor reads return None.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from tests._reference_rows import seed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="job repo integration tests require Postgres",
    ),
]


@pytest.fixture
def repo():
    db = SessionLocal()
    try:
        seed(db, clinics=[_TEST_CLINIC_ID], users=[_TEST_DOCTOR_ID]); db.commit()
        yield SqlJobRepo(db), db
    finally:
        db.close()


# Real doctor + clinic IDs in dev DB. clinic_id=1 confirmed seeded.
# doctor_id needs to be a real users.id with role=doctor; pick id=7 from
# CLAUDE.local.md test doctor record.
_TEST_DOCTOR_ID = 7
_TEST_CLINIC_ID = 1


def _cleanup_jobs(db):
    db.execute(
        text("DELETE FROM plan_generation_jobs WHERE doctor_id = :did AND clinic_id = :cid"),
        {"did": _TEST_DOCTOR_ID, "cid": _TEST_CLINIC_ID},
    )
    db.commit()


# ──────────────────────────────────────────────────────────────────────────
# Step 73 — CRUD lifecycle
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_returns_record(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={"foo": "bar"},
        request_hash="hash-1",
    )
    assert rec.status == "queued"
    assert rec.progress_step == "queued"
    assert rec.job_id


@pytest.mark.asyncio
async def test_get_returns_existing_job(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={"x": 1},
        request_hash="hash-2",
    )
    fetched = await repo_obj.get(
        job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=_TEST_CLINIC_ID
    )
    assert fetched is not None
    assert fetched.job_id == rec.job_id


@pytest.mark.asyncio
async def test_mark_running_then_progress_then_success(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-3",
    )
    await repo_obj.mark_running(job_id=rec.job_id, step="assess_patient_context")
    await repo_obj.update_progress(job_id=rec.job_id, step="llm_call")
    await repo_obj.mark_succeeded(
        job_id=rec.job_id, result={"phases": [], "__meta": {"input_tokens": 10}}
    )
    fetched = await repo_obj.get(
        job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=_TEST_CLINIC_ID
    )
    assert fetched.status == "succeeded"
    assert fetched.progress_step == "done"
    # mark_succeeded intentionally RETAINS __meta in result_json (safety/cost
    # provenance must survive), so the stored result keeps the __meta block.
    assert fetched.result == {"phases": [], "__meta": {"input_tokens": 10}}
    assert fetched.completed_at is not None


@pytest.mark.asyncio
async def test_mark_failed_records_error(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-4",
    )
    # Real lifecycle is queued -> running -> terminal; mark_failed only acts on
    # a 'running' job (a cancelled/queued job must not be flipped to failed).
    await repo_obj.mark_running(job_id=rec.job_id, step="assess_patient_context")
    await repo_obj.mark_failed(
        job_id=rec.job_id, code="LLM_UPSTREAM_ERROR", message="Anthropic 500"
    )
    fetched = await repo_obj.get(
        job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=_TEST_CLINIC_ID
    )
    assert fetched.status == "failed"
    assert fetched.error_code == "LLM_UPSTREAM_ERROR"
    assert fetched.error_message == "Anthropic 500"


@pytest.mark.asyncio
async def test_cancel_queued_job(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-5",
    )
    cancelled = await repo_obj.cancel(
        job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=_TEST_CLINIC_ID
    )
    assert cancelled is True


@pytest.mark.asyncio
async def test_cancel_completed_job_fails(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-6",
    )
    # Drive through 'running' so the job actually reaches a terminal 'succeeded'
    # (mark_succeeded only acts on a 'running' job) — only then is cancel refused.
    await repo_obj.mark_running(job_id=rec.job_id, step="assess_patient_context")
    await repo_obj.mark_succeeded(job_id=rec.job_id, result={})
    cancelled = await repo_obj.cancel(
        job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=_TEST_CLINIC_ID
    )
    assert cancelled is False


# ──────────────────────────────────────────────────────────────────────────
# Step 74 — Tenancy
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cross_clinic_get_returns_none(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-7",
    )
    fetched = await repo_obj.get(job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=99_999)
    assert fetched is None


@pytest.mark.asyncio
async def test_cross_doctor_get_returns_none(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-8",
    )
    fetched = await repo_obj.get(job_id=rec.job_id, doctor_id=999_999, clinic_id=_TEST_CLINIC_ID)
    assert fetched is None


@pytest.mark.asyncio
async def test_unknown_job_returns_none(repo):
    repo_obj, _ = repo
    fetched = await repo_obj.get(
        job_id=uuid.uuid4().hex,
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
    )
    assert fetched is None


@pytest.mark.asyncio
async def test_cancel_cross_tenant_fails(repo):
    repo_obj, db = repo
    _cleanup_jobs(db)
    rec = await repo_obj.create(
        doctor_id=_TEST_DOCTOR_ID,
        clinic_id=_TEST_CLINIC_ID,
        request_payload={},
        request_hash="hash-9",
    )
    cancelled = await repo_obj.cancel(
        job_id=rec.job_id, doctor_id=_TEST_DOCTOR_ID, clinic_id=99_999
    )
    assert cancelled is False
