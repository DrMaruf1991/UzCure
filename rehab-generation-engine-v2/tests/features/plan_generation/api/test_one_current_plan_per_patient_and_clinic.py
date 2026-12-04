"""One current plan per patient and clinic, and every engine plan names its clinic (ledger DD-6 / OM-29).

The invariant is the partial unique index uq_rehab_plans_one_current_per_patient_clinic
(patient_id, clinic_id) WHERE is_current_version (v970/v987/v1100) plus the delivery's supersede, which
is keyed by the same pair. A plan whose clinic_id is NULL escapes both: the supersede's
`clinic_id = :clinic_id` never matches it, and the unique index treats NULL clinics as distinct. The
audit measured NULL-clinic plans (DD_q1). These run the engine's real approve-and-activate transaction
on the MIGRATED schema (TEST_SCHEMA_SOURCE=migrated: the real index, FKs and triggers) and prove the
engine never writes such a plan: each delivered plan carries the job's clinic, and a second delivery
for the same patient leaves exactly one current plan, the new one, superseding the first.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from tests.features.plan_generation.api.current_plan_fixture import master_revision
from tests.features.plan_generation.api.current_plan_fixture import current_plan
from sqlalchemy import text

from app.features.plan_generation.application.activate_use_case import ApproveActivatePlanUseCase
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
from app.features.plan_generation.infrastructure.activation_transaction import SqlActivationTransaction
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from tests.features.plan_generation.api.test_approval import (  # noqa: F401 (fixtures)
    _seed_fk_targets,
    _seed_current_job,
    db_session,
)

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"), reason="Requires dedicated Postgres",
)]


def _approve_and_activate(job_id: str):
    from app.db.database import SessionLocal

    async def one():
        with SessionLocal() as db:
            return await ApproveActivatePlanUseCase(
                SqlJobRepo(db, commit_on_write=False), SqlPlanWriter(db, commit_on_write=False),
                SqlActivationTransaction(db),
            ).execute(ApprovalDecision(job_id=job_id, doctor_id=7, clinic_id=1,
                      kind=ApprovalDecisionKind.APPROVE, expected_edit_count=0, expected_master_revision=master_revision(db, job_id)), expected_patient_id=1)

    return asyncio.run(one())


def _plans(db):
    return db.execute(text(
        "SELECT id, clinic_id, is_current_version, parent_plan_id FROM rehab_plans "
        "WHERE patient_id = 1 ORDER BY id"
    )).all()


def test_a_delivered_engine_plan_names_the_jobs_clinic(db_session):
    outcome = _approve_and_activate(_seed_current_job(db_session))
    rows = _plans(db_session)
    assert [(r.id, r.clinic_id, r.is_current_version) for r in rows] == [(outcome.receipt.plan_id, 1, True)]


def test_a_second_delivery_leaves_exactly_one_current_plan(db_session):
    first = _approve_and_activate(_seed_current_job(db_session)).receipt.plan_id
    second = _approve_and_activate(_seed_current_job(db_session)).receipt.plan_id
    db_session.expire_all()
    rows = {r.id: r for r in _plans(db_session)}
    assert set(rows) == {first, second}
    assert [plan_id for plan_id, r in rows.items() if r.is_current_version] == [second]
    assert rows[second].parent_plan_id == first
    assert {r.clinic_id for r in rows.values()} == {1}
    valid = db_session.execute(text(
        "SELECT i.indisvalid FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
        "WHERE c.relname = 'uq_rehab_plans_one_current_per_patient_clinic'"
    )).scalar()
    if os.environ.get("TEST_SCHEMA_SOURCE") == "migrated":
        assert valid is True
