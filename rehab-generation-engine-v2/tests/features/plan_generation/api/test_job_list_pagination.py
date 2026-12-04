"""Stable, bounded pagination contract for the doctor's clinical-review queue."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.features.plan_generation.api.routes import (
    _decode_job_cursor,
    _encode_job_cursor,
    router,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.doctor_patient import DoctorPatient
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables


def _session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_tables(engine, PlanGenerationJob)
    create_tables(engine, DoctorPatient)
    db = sessionmaker(bind=engine)()
    # The queue lists only patients the doctor treats now (A-ISO-1).
    db.add(
        DoctorPatient(clinic_id=11, patient_id=101, doctor_id=7, role="specialist", status="active")
    )
    db.commit()
    return engine, db


def _job(
    job_id: str,
    *,
    doctor_id: int = 7,
    clinic_id: int = 11,
    patient_id: int = 101,
    status: str = "succeeded",
    verdict: str = "proceed",
    created_at: datetime,
) -> PlanGenerationJob:
    return PlanGenerationJob(
        id=job_id,
        doctor_id=doctor_id,
        clinic_id=clinic_id,
        patient_id=patient_id,
        request_payload={"patient_id": patient_id},
        request_hash=(job_id * 64)[:64],
        status=status,
        verdict=verdict,
        created_at=created_at,
    )


def test_keyset_pages_are_complete_unique_stable_and_two_queries() -> None:
    engine, db = _session()
    same_time = datetime(2026, 8, 23, 8, 0, tzinfo=timezone.utc)
    expected_ids = [f"review-{i:02d}" for i in range(13)]
    # Repeated timestamps prove that created_at alone is not a stable order.
    db.add_all(
        [
            _job(job_id, created_at=same_time - timedelta(minutes=i // 3))
            for i, job_id in enumerate(expected_ids)
        ]
    )
    # Rows outside any one authorization/filter dimension must not leak or count.
    db.add(_job("other-doctor", doctor_id=8, created_at=same_time))
    db.add(_job("other-clinic", clinic_id=12, created_at=same_time))
    db.add(_job("already-reviewed", status="approved", created_at=same_time))
    db.add(_job("other-patient", patient_id=102, created_at=same_time))
    db.add(_job("other-verdict", verdict="caution", created_at=same_time))
    db.commit()

    statements = 0

    def count_statement(*_args) -> None:
        nonlocal statements
        statements += 1

    event.listen(engine, "before_cursor_execute", count_statement)
    repo = SqlJobRepo(db)
    seen: list[str] = []
    boundary = None
    initial_scope_ids: set[str] | None = None
    page_number = 0
    while True:
        before_at, before_id = boundary or (None, None)
        before_queries = statements
        items, total, boundary = asyncio.run(
            repo.list_for_doctor(
                doctor_id=7,
                clinic_id=11,
                status="succeeded",
                patient_id=101,
                verdict="proceed",
                limit=4,
                before_created_at=before_at,
                before_job_id=before_id,
            )
        )
        assert statements - before_queries == 2  # full-scope COUNT + bounded limit+1 SELECT
        # Total is deliberately the live full filtered scope, not the number
        # remaining below this cursor. The concurrent insert appears in totals
        # after it commits but cannot drift into this traversal.
        assert total == (13 if page_number == 0 else 14)
        assert len(items) <= 4
        seen.extend(item.job_id for item in items)

        if page_number == 0:
            initial_scope_ids = set(expected_ids)
            # A newer concurrent row must not shift the already-started keyset
            # traversal or appear on a later page.
            db.add(_job("arrived-later", created_at=same_time + timedelta(minutes=1)))
            db.commit()
        page_number += 1
        if boundary is None:
            break

    assert initial_scope_ids is not None
    assert set(seen) == initial_scope_ids
    assert len(seen) == len(set(seen)) == 13
    assert "arrived-later" not in seen


def test_cursor_is_opaque_round_trips_and_is_bound_to_filters() -> None:
    created_at = datetime(2026, 8, 23, 8, 0, tzinfo=timezone.utc)
    cursor = _encode_job_cursor(
        created_at,
        "review-09",
        status_filter="succeeded",
        patient_id=101,
        verdict="caution",
    )
    assert _decode_job_cursor(
        cursor,
        status_filter="succeeded",
        patient_id=101,
        verdict="caution",
    ) == (created_at, "review-09")

    with pytest.raises(HTTPException) as mismatch:
        _decode_job_cursor(
            cursor,
            status_filter="succeeded",
            patient_id=102,
            verdict="caution",
        )
    assert mismatch.value.status_code == 422

    with pytest.raises(HTTPException) as malformed:
        _decode_job_cursor(
            "not-a-valid-cursor",
            status_filter="succeeded",
            patient_id=101,
            verdict="caution",
        )
    assert malformed.value.status_code == 422


def test_openapi_exposes_typed_bounded_contract() -> None:
    app = FastAPI()
    app.include_router(router, prefix="/api/plans")
    operation = app.openapi()["paths"]["/api/plans/jobs"]["get"]
    params = {parameter["name"]: parameter["schema"] for parameter in operation["parameters"]}

    status_schema = params["status"]["anyOf"][0]
    verdict_schema = params["verdict"]["anyOf"][0]
    assert set(status_schema["enum"]) == {
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "approving",
        "approved",
        "rejected",
        "needs_clinician_input",
    }
    assert set(verdict_schema["enum"]) == {
        "proceed",
        "caution",
        "insufficient_information",
        "contraindicated",
        "evidence_unavailable",
        # A technical stop is its own verdict (doctor_draft._VERDICT_BY_CAUSE).
        "technical_interruption",
    }
    assert params["patient_id"]["anyOf"][0]["minimum"] == 1
    assert params["limit"]["minimum"] == 1
    assert params["limit"]["maximum"] == 100
    assert params["limit"]["default"] == 24
    assert params["cursor"]["anyOf"][0]["maxLength"] == 512


def test_the_review_queue_leaves_out_patients_the_doctor_no_longer_treats() -> None:
    engine, db = _session()
    at = datetime(2026, 8, 23, 8, 0, tzinfo=timezone.utc)
    db.add(_job("still-treating", created_at=at))
    db.add(_job("discharged", patient_id=102, created_at=at))
    # A job with no patient has no assignment to lose, and stays listed.
    db.add(_job("no-patient", patient_id=None, created_at=at))
    db.commit()
    items, total, _ = asyncio.run(
        SqlJobRepo(db).list_for_doctor(doctor_id=7, clinic_id=11, limit=10)
    )
    assert sorted(item.job_id for item in items) == ["no-patient", "still-treating"]
    assert total == 2


def test_the_review_queue_never_loads_payloads_checkpoints_or_traces() -> None:
    engine, db = _session()
    db.add(_job("review-00", created_at=datetime(2026, 8, 23, 8, 0, tzinfo=timezone.utc)))
    db.commit()
    statements: list[str] = []

    def listener(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    items, total, _ = asyncio.run(
        SqlJobRepo(db).list_for_doctor(doctor_id=7, clinic_id=11, limit=4)
    )
    assert [item.job_id for item in items] == ["review-00"] and total == 1
    page = statements[-1]
    for column in (
        "request_payload",
        "candidate_checkpoint_json",
        "failure_trace_json",
        "original_result_json",
    ):
        assert column not in page, f"the queue decrypts {column} for every row"
