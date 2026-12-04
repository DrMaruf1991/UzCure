"""Concurrency safety (Step 127).

Multiple jobs created concurrently for different doctors must not collide
on UUID generation, request_hash uniqueness, or DB constraints.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from tests._reference_rows import seed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="concurrency test requires Postgres",
    ),
]


_TEST_DOCTOR_ID = 7
_TEST_CLINIC_ID = 1


@pytest.fixture(autouse=True)
def _cleanup():
    db = SessionLocal()
    try:
        db.execute(
            text(
                "DELETE FROM plan_generation_jobs "
                "WHERE doctor_id = :did AND clinic_id = :cid"
            ),
            {"did": _TEST_DOCTOR_ID, "cid": _TEST_CLINIC_ID},
        )
        db.commit()
        seed(db, clinics=[_TEST_CLINIC_ID], users=[_TEST_DOCTOR_ID]); db.commit()
        yield
        db.execute(
            text(
                "DELETE FROM plan_generation_jobs "
                "WHERE doctor_id = :did AND clinic_id = :cid"
            ),
            {"did": _TEST_DOCTOR_ID, "cid": _TEST_CLINIC_ID},
        )
        db.commit()
    finally:
        db.close()


@pytest.mark.asyncio
async def test_20_concurrent_creates_succeed():
    """20 enqueues — every job should land with a unique id; no collision."""

    async def _one(i: int):
        db = SessionLocal()
        try:
            repo = SqlJobRepo(db)
            rec = await repo.create(
                doctor_id=_TEST_DOCTOR_ID,
                clinic_id=_TEST_CLINIC_ID,
                request_payload={"i": i},
                request_hash=f"hash-conc-{i}",
            )
            return rec.job_id
        finally:
            db.close()

    ids = await asyncio.gather(*(_one(i) for i in range(20)))
    assert len(ids) == 20
    assert len(set(ids)) == 20  # all unique


@pytest.mark.asyncio
async def test_concurrent_lifecycle_isolated():
    """Two jobs progressing in parallel — state changes do not bleed."""

    async def _flow(i: int):
        db = SessionLocal()
        try:
            repo = SqlJobRepo(db)
            rec = await repo.create(
                doctor_id=_TEST_DOCTOR_ID,
                clinic_id=_TEST_CLINIC_ID,
                request_payload={"i": i},
                request_hash=f"hash-life-{i}",
            )
            await repo.mark_running(job_id=rec.job_id, step=f"step-{i}")
            await repo.mark_succeeded(job_id=rec.job_id, result={"i": i})
            fetched = await repo.get(
                job_id=rec.job_id,
                doctor_id=_TEST_DOCTOR_ID,
                clinic_id=_TEST_CLINIC_ID,
            )
            return fetched
        finally:
            db.close()

    a, b = await asyncio.gather(_flow(1), _flow(2))
    assert a.status == "succeeded"
    assert b.status == "succeeded"
    assert a.job_id != b.job_id
