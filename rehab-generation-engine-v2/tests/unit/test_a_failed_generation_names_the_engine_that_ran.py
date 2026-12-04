"""A failed generation's clinical-ledger row names the engine that ran it (ledger E2-9).

`write_failure_audit` let `audit_service.log` stamp `engine_version` from app/core/manifest.ENGINE_VERSION
("6.1.0", the host API's version), while every plan row the same engine writes says 'v2'. "Which engine attempted
this plan?" then had two answers in the tamper-evident ledger, and the failed row named no LLM contract at all.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation import engine_identity
from app.features.plan_generation.engine_identity import CONTRACT_VERSION
from app.features.plan_generation.jobs.failure_audit import write_failure_audit
from app.models.ai_audit_log import AIAuditLog
from app.models.rehab_plan import RehabPlan
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    create_tables(engine, AIAuditLog)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()


def test_the_failed_row_names_the_same_engine_as_its_plans_and_the_llm_contract(db):
    write_failure_audit(db, payload={"patient_id": 7, "doctor_id": 3}, job_id="job-e29",
                        code="JOB_TIMEOUT", message="Generation exceeded its deadline.")

    row = db.query(AIAuditLog).one()
    assert row.engine_version == engine_identity.ENGINE_VERSION
    assert row.input_data == {"job_id": "job-e29", "failure_code": "JOB_TIMEOUT",
                              "contract_version": CONTRACT_VERSION}


def test_the_identity_fits_the_columns_that_store_it():
    width = min(AIAuditLog.__table__.c.engine_version.type.length,
                RehabPlan.__table__.c.engine_version.type.length)
    assert len(engine_identity.ENGINE_VERSION) <= width


def test_plan_rows_take_their_engine_version_from_the_same_identity():
    from pathlib import Path

    import app.features.plan_generation.infrastructure.plan_writer as plan_writer

    source = Path(plan_writer.__file__).read_text(encoding="utf-8")
    assert "'v2'," not in source, "plan rows still write a literal engine version"
    assert ":engine_version" in source
