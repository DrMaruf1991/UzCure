"""The review ledger preserves decisions and cannot cross patient clinics."""

import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError


def test_review_migration_immutability_and_patient_rls():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires PostgreSQL (TEST_DATABASE_URL); the test works in its own schema, rolled back")
    engine = create_engine(url)
    path = (
        Path(__file__).resolve().parents[2] / "alembic/versions/v1192_patient_education_reviews.py"
    )
    spec = importlib.util.spec_from_file_location("education_review_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            assert (
                "test" in connection.execute(text("select current_database()")).scalar_one()
            )
            schema = "education_review_test_" + uuid4().hex
            connection.execute(text(f"create schema {schema}"))
            connection.execute(text(f"set local search_path to {schema}"))
            for table in ("clinics", "users", "rehab_plans", "patient_education_cards"):
                connection.execute(text(f"create table {table}(id integer primary key)"))
                connection.execute(text(f"insert into {table} values (1),(2)"))
            connection.execute(
                text("create table patients(id integer primary key,clinic_id integer)")
            )
            connection.execute(text("insert into patients values(1,1),(2,2)"))
            connection.execute(
                text("create table plan_generation_jobs(id varchar(36) primary key)")
            )
            connection.execute(text("insert into plan_generation_jobs values('job')"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                migration.downgrade()
                migration.upgrade()
            connection.execute(
                text("""insert into patient_education_reviews
                (card_id,patient_id,clinic_id,plan_id,job_id,job_edit_count,plan_revision,content_hash,
                 evidence_hash,evidence_ids,reviewer_user_id,valid_until)
                values (1,1,1,1,'job',0,'revision','content','evidence','["12345"]',1,now()+interval '1 day')""")
            )
            for assignment in (
                "content_hash='tampered'",
                "evidence_hash='tampered'",
                "patient_id=2",
            ):
                with pytest.raises(IntegrityError):
                    with connection.begin_nested():
                        connection.execute(
                            text(f"update patient_education_reviews set {assignment}")
                        )
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(RuntimeError, match="history must be preserved"):
                    migration.downgrade()
            # A reader role of the test's own: the gate database has no environment roles
            # (the former "preview_api" existed only on one host). Created inside this transaction.
            connection.execute(text(
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'v1192_rls_reader') "
                "THEN CREATE ROLE v1192_rls_reader NOLOGIN; END IF; END $$"
            ))
            connection.execute(text(f"grant usage on schema {schema} to v1192_rls_reader"))
            connection.execute(
                text("grant select on all tables in schema " + schema + " to v1192_rls_reader")
            )
            connection.execute(text("set local role v1192_rls_reader"))
            connection.execute(text("select set_config('app.clinic_id','2',true)"))
            assert (
                connection.execute(
                    text("select count(*) from patient_education_reviews")
                ).scalar_one()
                == 0
            )
            connection.execute(text("select set_config('app.clinic_id','1',true)"))
            assert (
                connection.execute(
                    text("select count(*) from patient_education_reviews")
                ).scalar_one()
                == 1
            )
            connection.execute(text("reset role"))
            connection.execute(
                text("update patient_education_reviews set revoked_at=now(),revoked_by_user_id=2")
            )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        text(
                            "update patient_education_reviews set revoked_at=null,revoked_by_user_id=null"
                        )
                    )
        finally:
            transaction.rollback()
    engine.dispose()

