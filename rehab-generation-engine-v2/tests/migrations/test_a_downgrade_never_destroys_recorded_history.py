"""A downgrade refuses to destroy recorded facts it cannot give back (R3, 2026-10-09).

The chain already holds this invariant in eight revisions: v1189 refuses to narrow a
script-specific language tag, v1191/v1192 keep paid-work and clinician-review history,
v1193 keeps usage provenance, v1197/v1201/v1204 keep permission and native-media
history and count it as the owner with FORCE RLS lifted (an RLS-filtered empty answer
is not authority to destroy). Five revisions of the same release window did not:

  v1208  DROP TABLE exercise_media_registrations   a clinic's media registrations
  v1206  DROP COLUMN engine_commit / image_id       which build wrote a paid call
  v1205  DROP TABLE daily_log_reviews               clinician check-in reviews
  v1196  timestamptz -> date                        the time a snapshot was taken
  v1188  DROP COLUMN generation_deadline_at         a job's admitted deadline

Measured on ISOLATED-PG as the deploy's migration role: each ran to completion over
populated rows and the facts were gone. A downgrade below one of these revisions is
the operator's recovery path (`alembic downgrade -1`); the same rows then come back
empty, or recomputed to a different value, with nothing said.

Each test populates exactly the fact the revision would destroy, asks alembic to step
below it, and requires a refusal that leaves the database at the revision it started
from with the fact intact; with the fact absent (or reconstructible by the upgrade)
the same downgrade still runs, so `downgrade base` on an empty database keeps passing.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")


def _sql(db, *statements, scalar=None):
    """Run as the superuser with FK and trigger enforcement off: the fixture rows need
    no parents, and no guard trigger decides what a downgrade may destroy."""
    engine = create_engine(db.superuser_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL session_replication_role = replica"))
            for statement in statements:
                conn.execute(text(statement))
            return conn.execute(text(scalar)).scalar() if scalar else None
    finally:
        engine.dispose()


def _version(db):
    return _sql(db, scalar="SELECT version_num FROM alembic_version")


def _refused(db, target, reason):
    result = alembic_as_owner(db, "downgrade", target, check=False)
    output = result.stdout + result.stderr
    assert result.returncode != 0, f"downgrade to {target} destroyed recorded history:\n{output[-1500:]}"
    assert reason in output.lower(), output[-1500:]


_JOB = ("INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, request_hash, request_payload, "
        "created_at, generation_deadline_at{extra_cols}) VALUES ('r3-job', 1, 1, repeat('a', 64), "
        "'\\x00'::bytea, '2026-10-09 10:00:00+00', {deadline}{extra_vals})")


def test_v1208_keeps_a_clinics_media_registrations():
    with deploy_role_database("r3h8") as db:
        alembic_as_owner(db, "upgrade", "head")
        # Start at v1208 itself, as every other case starts at its own revision: the head
        # is no longer v1208 (v1209..v1215 followed), and a refused downgrade keeps the head.
        alembic_as_owner(db, "downgrade", "v1208_exercise_media_registrations")
        _sql(db, "INSERT INTO exercise_media_registrations (exercise_id, clinic_id, managed_object_id, "
                 "created_by, created_at) VALUES ('X_001', 2, 'obj', 1, now())")
        _refused(db, "v1207_native_catalogue_registration", "clinic media registrations must be preserved; downgrade refused")
        assert _version(db) == "v1208_exercise_media_registrations"
        assert _sql(db, scalar="SELECT count(*) FROM exercise_media_registrations") == 1
        _sql(db, "DELETE FROM exercise_media_registrations")
        alembic_as_owner(db, "downgrade", "v1207_native_catalogue_registration")


def test_v1206_keeps_the_build_that_wrote_each_row():
    with deploy_role_database("r3h6") as db:
        alembic_as_owner(db, "upgrade", "head")
        alembic_as_owner(db, "downgrade", "v1206_rows_name_their_build")
        _sql(db, _JOB.format(deadline="'2026-10-09 10:04:00+00'", extra_cols=", engine_commit",
                             extra_vals=", 'e6fb709'"))
        _refused(db, "v1205_daily_log_reviews", "recorded build identity must be preserved; downgrade refused")
        assert _version(db) == "v1206_rows_name_their_build"
        assert _sql(db, scalar="SELECT engine_commit FROM plan_generation_jobs") == "e6fb709"
        _sql(db, "UPDATE plan_generation_jobs SET engine_commit = NULL")
        _sql(db, "INSERT INTO retrieval_embedding_calls (reservation_token, ledger_key, purpose, model, "
                 "input_count, input_chars, inputs_sha256, image_id) VALUES ('t', 'k', 'p', 'm', 1, 1, "
                 "repeat('b', 64), 'sha256:x')")
        _refused(db, "v1205_daily_log_reviews", "recorded build identity must be preserved; downgrade refused")
        _sql(db, "UPDATE retrieval_embedding_calls SET image_id = NULL")
        alembic_as_owner(db, "downgrade", "v1205_daily_log_reviews")
        assert _sql(db, scalar="SELECT count(*) FROM plan_generation_jobs") == 1


def test_v1205_keeps_clinician_check_in_reviews():
    with deploy_role_database("r3h5") as db:
        alembic_as_owner(db, "upgrade", "head")
        alembic_as_owner(db, "downgrade", "v1205_daily_log_reviews")
        _sql(db, "INSERT INTO daily_log_reviews (daily_log_id, patient_id, review_code, triggered_at) "
                 "VALUES (1, 1, 'pain_high', now())")
        _refused(db, "v1204_native_media_access", "clinician review history must be preserved; downgrade refused")
        assert _version(db) == "v1205_daily_log_reviews"
        assert _sql(db, scalar="SELECT count(*) FROM daily_log_reviews") == 1
        _sql(db, "DELETE FROM daily_log_reviews")
        alembic_as_owner(db, "downgrade", "v1204_native_media_access")


def test_v1196_keeps_the_time_a_snapshot_was_taken():
    with deploy_role_database("r3h96") as db:
        alembic_as_owner(db, "upgrade", "head")
        alembic_as_owner(db, "downgrade", "v1196_progress_snapshot_date")
        _sql(db, "INSERT INTO progress_snapshots (patient_id, snapshot_date) VALUES (1, '2026-10-09 13:45:00+00')")
        _refused(db, "v1195_education_review_lifetime", "snapshot times must be preserved; downgrade refused")
        assert _version(db) == "v1196_progress_snapshot_date"
        _sql(db, "UPDATE progress_snapshots SET snapshot_date = '2026-10-09 00:00:00+00'")
        alembic_as_owner(db, "downgrade", "v1195_education_review_lifetime")
        assert str(_sql(db, scalar="SELECT snapshot_date FROM progress_snapshots")) == "2026-10-09"


def test_v1188_keeps_an_admitted_deadline_the_upgrade_cannot_recompute():
    with deploy_role_database("r3h88") as db:
        alembic_as_owner(db, "upgrade", "head")
        alembic_as_owner(db, "downgrade", "v1188_submission_deadline")
        _sql(db, _JOB.format(deadline="'2026-10-09 11:00:00+00'", extra_cols="", extra_vals=""))
        _refused(db, "v1187_replaced_plans_are_expired", "generation deadlines must be preserved; downgrade refused")
        assert _version(db) == "v1188_submission_deadline"
        # Nothing recorded (a legacy NULL) loses nothing: the downgrade runs, and the
        # upgrade's backfill writes the legacy value, which converts back exactly.
        _sql(db, "UPDATE plan_generation_jobs SET generation_deadline_at = NULL")
        alembic_as_owner(db, "downgrade", "v1187_replaced_plans_are_expired")
        alembic_as_owner(db, "upgrade", "v1188_submission_deadline")
        assert str(_sql(db, scalar="SELECT generation_deadline_at - created_at FROM plan_generation_jobs")) == "0:04:00"
        alembic_as_owner(db, "downgrade", "v1187_replaced_plans_are_expired")
        assert _sql(db, scalar="SELECT count(*) FROM plan_generation_jobs") == 1
