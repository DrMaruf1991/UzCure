"""An engine evidence-ledger row names its clinic (ledger DD-7 / OM-31).

Migration v946 added evidence_ledger.clinic_id (FK and index) and deliberately left existing rows NULL
(`_BACKFILL_BLOCKED`: the immutability trigger forbids the UPDATE), stating that new rows must populate
it at INSERT. The model never declared the column, so SQLAlchemy left it out of every INSERT and every
row the engine wrote carried clinic_id NULL. The writer now sets the job's clinic, and the model declares
the column the migrated schema has (tests/migrations/test_schema_drift_gate.py no longer lists it as
migration-only).
"""

from __future__ import annotations

import os

import pytest

from app.features.plan_generation.infrastructure import ledger_writer
from tests.features.plan_generation.infrastructure.test_ledger_row_carries_the_evidence_pack import (
    _DB,
    _outcome,
)
from tests.features.plan_generation.jobs.test_worker import _good_plan


def _cmd(clinic_id: int):
    from app.features.plan_generation.domain import GeneratePlanCommand

    return GeneratePlanCommand.model_validate(
        {"doctor_id": 1, "clinic_id": clinic_id, "patient_id": 7, "case_history_text": "x" * 30,
         "output_language": "en"}
    )


@pytest.mark.parametrize("clinic_id", [1, 42])
def test_the_engine_ledger_row_carries_the_jobs_clinic(clinic_id):
    db = _DB()
    ledger_writer.write_ledger_entry(db, cmd=_cmd(clinic_id), outcome=_outcome(_good_plan()))
    assert db.entry.clinic_id == clinic_id


def test_the_model_declares_the_column_the_migration_added():
    from app.models.evidence_ledger import EvidenceLedger

    column = EvidenceLedger.__table__.c.clinic_id
    assert column.nullable  # historical rows stay NULL: v946 could not backfill them
    assert {fk.target_fullname for fk in column.foreign_keys} == {"clinics.id"}


@pytest.mark.skipif("sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"),
                    reason="evidence_ledger has PostgreSQL ARRAY columns")
def test_the_inserted_row_on_postgres_holds_the_clinic():
    from sqlalchemy import text

    from app.db.database import SessionLocal
    from tests.support import ensure_referenced_rows

    with SessionLocal() as session:
        ensure_referenced_rows(session, clinic_id=42)
        session.commit()
        plan_id = ledger_writer.write_ledger_entry(session, cmd=_cmd(42), outcome=_outcome(_good_plan()))
        stored = session.execute(
            text("SELECT clinic_id FROM evidence_ledger WHERE plan_id = :id"), {"id": plan_id}
        ).scalar_one()
    assert stored == 42
