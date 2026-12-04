"""Provider-call accounting survives job and patient deletion; its clinical payload does not (ROOT-LEDGER S6).

Staging 2026-10-11 (scratchpad/staging-probes/S6/before.txt): `plan_generation_calls` min id 1660,
14 rows of 1673 written; `plan_generation_calls_generation_job_id_fkey` and `fk_plan_call_refresh`
are ON DELETE CASCADE, and `plan_generation_jobs.patient_id` cascades from patients (v1150), so
deleting a patient deleted the paid-call accounting of every one of its jobs.

Invariant, on the real migrated chain as the deploy roles (TEST_DATABASE_URL): a patient deleted by
a clinic-scoped session (FORCE RLS on) leaves each call row with its tokens, cost, model, stage and
outcome; its request/response/observation JSON and prompt_sha are NULL, payload_erased_at is set,
job_id is the stable pseudonym `erased:<29 hex>` (36 chars) shared by the job's calls and its
retrieval embedding rows, and generation_job_id is NULL. No accounting FK cascades.
"""
from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

JOB = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
OTHER = "0f9e8d7c6b5a49382716f5e4d3c2b1a0"
PSEUDONYM = "erased:" + hashlib.sha256(JOB.encode()).hexdigest()[:29]


def _seed(conn) -> None:
    from tests._reference_rows import seed

    seed(conn, users=[1], patients=[(7, 1), (8, 1)])
    for job, patient in ((JOB, 7), (OTHER, 8)):
        conn.execute(text(
            "INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, patient_id, request_payload, request_hash, "
            "status, attempt_count, edit_count) VALUES (:i, 1, 1, :p, '\\x00', :i, 'succeeded', 0, 0)"),
            {"i": job, "p": patient})
        for index, stage in enumerate(("assess_patient_context", "author_grounded_rehabilitation_plan")):
            conn.execute(text(
                "INSERT INTO plan_generation_calls (job_id, attempt_no, stage, call_index, provider, model, outcome, "
                "input_tokens, cached_tokens, output_tokens, estimated_cost_usd, prompt_sha, request_json, "
                "response_json, provider_observation_json) VALUES (:j, 1, :s, :n, 'openai', 'gpt-6-sol', "
                "'completed', 1000, 0, 200, 0.012345, :sha, 'ciphertext-request', 'ciphertext-response', "
                "'ciphertext-observation')"),
                {"j": job, "s": stage, "n": index, "sha": "f" * 64})
        conn.execute(text(
            "INSERT INTO retrieval_embedding_calls (reservation_token, ledger_key, job_id, purpose, request_index, "
            "provider, model, input_count, input_chars, inputs_sha256, outcome, input_tokens, estimated_cost_usd) "
            "VALUES (:r, :j, :j, 'query', 0, 'openai', 'text-embedding-3-small', 3, 120, :sha, 'completed', 40, "
            "0.000001)"),
            {"r": job[:32], "j": job, "sha": "e" * 64})


def test_patient_deletion_keeps_call_accounting_and_erases_its_payload():
    with deploy_role_database("v1220") as db:
        alembic_as_owner(db, "upgrade", "head")
        su = create_engine(db.superuser_url)
        owner = create_engine(db.owner_url)
        try:
            with su.begin() as conn:
                _seed(conn)
            # The owner is under FORCE RLS like the runtime; a clinic-scoped session deletes the patient.
            with owner.begin() as conn:
                conn.execute(text("SELECT set_config('app.clinic_id', '1', true)"))
                conn.execute(text("DELETE FROM patients WHERE id = 7"))
            with su.connect() as conn:
                calls = conn.execute(text(
                    "SELECT job_id, generation_job_id, stage, model, outcome, input_tokens, output_tokens, "
                    "estimated_cost_usd, request_json, response_json, provider_observation_json, prompt_sha, "
                    "payload_erased_at IS NOT NULL FROM plan_generation_calls ORDER BY id")).fetchall()
                embeddings = conn.execute(text(
                    "SELECT job_id, ledger_key, input_tokens FROM retrieval_embedding_calls ORDER BY id")).fetchall()
                jobs = conn.execute(text("SELECT id FROM plan_generation_jobs ORDER BY id")).scalars().all()
                fks = dict(conn.execute(text(
                    "SELECT conname, confdeltype FROM pg_constraint WHERE contype = 'f' AND conrelid::regclass::text "
                    "IN ('plan_generation_calls', 'retrieval_embedding_calls')")).fetchall())
        finally:
            su.dispose()
            owner.dispose()

    assert jobs == [OTHER], "the deleted patient's job is gone"
    assert len(calls) == 4, f"accounting rows were deleted with the job: {len(calls)} of 4 left"
    erased = [row for row in calls if row[0] != OTHER]
    kept = [row for row in calls if row[0] == OTHER]
    assert len(erased) == 2 and len(kept) == 2
    for row in erased:
        assert row[0] == PSEUDONYM and len(row[0]) == 36
        assert row[1] is None, "a detached row references no job"
        assert row[3:7] == ("gpt-6-sol", "completed", 1000, 200) and float(row[7]) == pytest.approx(0.012345)
        assert row[8:12] == (None, None, None, None), "the clinical payload is erased"
        assert row[12] is True
    for row in kept:
        assert row[1] == OTHER and bytes(row[8]) == b"ciphertext-request" and row[12] is False
    assert sorted(embeddings) == sorted([(PSEUDONYM, PSEUDONYM, 40), (OTHER, OTHER, 40)])
    assert "c" not in fks.values(), f"an accounting FK still cascades: {fks}"
    assert fks.get("fk_plan_call_refresh") == "n"
