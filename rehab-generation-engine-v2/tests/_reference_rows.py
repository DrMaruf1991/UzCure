"""Seed the rows a test's generation records refer to (E4-2).

The SQLite test database does not enforce foreign keys, so engine fixtures wrote jobs,
calls and usage rows for clinics, doctors and patients that did not exist, and passed;
on the migrated PostgreSQL schema (TEST_SCHEMA_SOURCE=migrated) every one of them
violated plan_generation_jobs_clinic_id_fkey and its siblings. A fixture now seeds its
references with `seed(...)`: idempotent (an existing row is kept as it is), on SQLite and
PostgreSQL alike, and only the NOT NULL columns each table requires.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterable

from sqlalchemy import text


def _insert(bind, table: str, columns: str, values: str, params: dict) -> None:
    dialect = bind.dialect.name if hasattr(bind, "dialect") else bind.get_bind().dialect.name
    if dialect == "postgresql":
        sql = f"INSERT INTO {table} ({columns}) VALUES ({values}) ON CONFLICT DO NOTHING"
    else:
        sql = f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({values})"
    bind.execute(text(sql), params)


def _insert_job(bind, job_id: str, clinic_id: int, doctor_id: int) -> None:
    # Core insert so the EncryptedJSON payload is encrypted exactly as the ORM writes it.
    from app.models.plan_generation_job import PlanGenerationJob

    table = PlanGenerationJob.__table__
    dialect = bind.dialect.name if hasattr(bind, "dialect") else bind.get_bind().dialect.name
    values = {"id": job_id, "doctor_id": doctor_id, "clinic_id": clinic_id, "request_payload": {},
              "request_hash": job_id, "status": "running", "attempt_count": 1}
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = pg_insert(table).values(**values).on_conflict_do_nothing()
    else:
        stmt = table.insert().values(**values).prefix_with("OR IGNORE")
    bind.execute(stmt)


def seed(
    bind,
    *,
    clinics: Iterable[int] = (),
    users: Iterable[int] = (),
    patients: Iterable[tuple[int, int]] = (),
    plans: Iterable[tuple[int, int, int]] = (),
    jobs: Iterable[tuple[str, int, int]] = (),
    role: str = "doctor",
) -> None:
    """clinics: ids; users: ids; patients: (id, clinic_id); plans: (id, patient_id, clinic_id);
    jobs: (job_id, clinic_id, doctor_id).

    `bind` is a Session or a Connection. The caller commits. A patient's clinic and
    user (id = patient id + 10_000_000) are seeded with it; a plan's patient must be
    listed or already exist. A job's clinic and doctor are seeded with it: a call-ledger
    row refers to its job (plan_generation_calls_generation_job_id_fkey, v1150), and the
    worker only ever opens a ledger for a job it claimed, so a test that drives the
    ledger directly stands in for that claim with a running job row.
    """
    for clinic_id in clinics:
        _insert(bind, "clinics", "id, name, slug", ":id, :name, :slug",
                {"id": clinic_id, "name": f"Test clinic {clinic_id}", "slug": f"test-clinic-{clinic_id}"})
    for user_id in users:
        _insert(bind, "users", "id, role, is_active, phone_verified, created_at, updated_at",
                ":id, :role, true, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP",
                {"id": user_id, "role": role})
    for patient_id, clinic_id in patients:
        seed(bind, clinics=[clinic_id])
        user_id = 10_000_000 + patient_id
        _insert(bind, "users", "id, role, is_active, phone_verified, created_at, updated_at",
                ":id, 'patient', true, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP", {"id": user_id})
        # enrollment_status is NOT NULL in the migrated schema (v713, v1042); the ORM
        # default never runs for a raw INSERT.
        _insert(bind, "patients", "id, clinic_id, user_id, enrollment_status", ":id, :clinic, :user, 'active'",
                {"id": patient_id, "clinic": clinic_id, "user": user_id})
    for job_id, clinic_id, doctor_id in jobs:
        seed(bind, clinics=[clinic_id], users=[doctor_id])
        _insert_job(bind, job_id, clinic_id, doctor_id)
    for plan_id, patient_id, clinic_id in plans:
        _insert(bind, "rehab_plans",
                "id, version_number, patient_id, clinic_id, diagnosis, diagnosis_hash",
                ":id, 1, :patient, :clinic, '', ''",
                {"id": plan_id, "patient": patient_id, "clinic": clinic_id})


LEDGER_TEST_CLINIC = 990_001
LEDGER_TEST_DOCTOR = 990_001


@contextmanager
def ledgers_open_for_claimed_jobs(monkeypatch):
    """Tests that open `call_ledger.begin(job_id, ...)` themselves stand in for the worker.

    The worker opens a ledger only for the job it has just claimed (worker.py,
    `call_ledger.begin` after the claim), so that job row exists. These tests name a
    job id and never write the row: SQLite (no FK enforcement) accepted their call
    rows, the migrated schema refuses them (plan_generation_calls_generation_job_id_fkey,
    v1150). While this is active, `call_ledger.begin` first writes the running job row
    the claim would have left (with its clinic, doctor and claimant: mark_running stamps
    worker_id, and job_repo.claim_fence matches on it); the rows are removed after.
    """
    from app.db.database import SessionLocal
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.jobs.identity import get_worker_id
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob

    real_begin = call_ledger.begin
    seeded: list[str] = []

    def begin(job_id, *args, **kwargs):
        with SessionLocal() as session:
            seed(session, jobs=[(str(job_id), LEDGER_TEST_CLINIC, LEDGER_TEST_DOCTOR)])
            session.query(PlanGenerationJob).filter(PlanGenerationJob.id == str(job_id)).update(
                {"worker_id": get_worker_id()}, synchronize_session=False)
            session.commit()
        seeded.append(str(job_id))
        return real_begin(job_id, *args, **kwargs)

    monkeypatch.setattr(call_ledger, "begin", begin)
    try:
        yield
    finally:
        if seeded:
            with SessionLocal() as session:
                session.query(PlanGenerationCall).filter(PlanGenerationCall.job_id.in_(seeded)).delete(
                    synchronize_session=False)
                session.query(PlanGenerationJob).filter(PlanGenerationJob.id.in_(seeded)).delete(
                    synchronize_session=False)
                session.commit()
