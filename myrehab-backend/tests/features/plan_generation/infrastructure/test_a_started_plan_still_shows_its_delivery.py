"""A doctor sees the delivery of a legacy-approved plan however far the patient
has taken it: a started, paused or finished plan reached the patient too
(P2-T9 review, Minor)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.features.plan_generation.infrastructure.activation_transaction import (
    SqlActivationTransaction,
)
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan

_AT = datetime(2026, 5, 21, 12, tzinfo=timezone.utc)


def _legacy_view(plan_status: str, *, delivered_at=_AT):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=[PlanGenerationJob.__table__, RehabPlan.__table__])
    try:
        with sessionmaker(bind=engine)() as db:
            db.add(
                RehabPlan(
                    id=7,
                    patient_id=99,
                    clinic_id=1,
                    doctor_id=42,
                    diagnosis="d",
                    status=plan_status,
                    is_approved=True,
                    approved_by_id=42,
                    approved_at=_AT,
                    delivered_at=delivered_at,
                    output_language="uz",
                )
            )
            db.add(
                PlanGenerationJob(
                    id="job-1",
                    doctor_id=42,
                    clinic_id=1,
                    patient_id=99,
                    request_payload={},
                    request_hash="h1",
                    status="approved",
                    plan_id=7,
                    edit_count=0,
                )
            )
            db.commit()
            return SqlActivationTransaction(db)._legacy_receipt(
                job_id="job-1", doctor_id=42, clinic_id=1
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize("plan_status", ["delivered", "active", "paused", "completed"])
def test_a_plan_the_patient_has_reached_shows_its_delivery(plan_status):
    receipt = _legacy_view(plan_status)
    assert receipt is not None, f"a {plan_status} plan reached the patient"
    assert receipt.plan_id == 7 and receipt.delivered_at is not None and receipt.replayed


def test_an_approved_plan_not_yet_delivered_shows_nothing():
    assert _legacy_view("approved", delivered_at=None) is None
