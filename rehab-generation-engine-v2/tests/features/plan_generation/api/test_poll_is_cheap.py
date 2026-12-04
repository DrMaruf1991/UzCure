"""An unchanged poll is a 304 from one indexed read with no writes, and every
answer carries the caching contract of program C3 (A-POLL-1)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.core.config import get_settings
from app.db.database import get_db
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.routes import router
from app.features.plan_generation.application.generation_condition import (
    CALL_FLOOR_KEY,
    MANUAL_RETRY_EVENT,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_episode import PlanGenerationEpisode
from tests.fixture_schema import create_tables

_WRITES = ("INSERT", "UPDATE", "DELETE")


@pytest.fixture
def api():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationEpisode.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationCall.__table__,
            PlanGenerationEvent.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id="poll-job",
                doctor_id=7,
                clinic_id=11,
                patient_id=None,
                request_payload={"output_language": "en"},
                request_hash="poll",
                status="running",
                progress_step="assess_patient_context",
                worker_id="host:1:beef",
                heartbeat_at=datetime.now(timezone.utc),
            )
        )
        db.commit()

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=7, role="doctor"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    yield TestClient(app), engine, factory
    engine.dispose()


def _counting(engine):
    statements: list[str] = []

    def listener(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    return statements, listener


def test_an_unchanged_poll_is_a_304_with_two_reads_and_no_writes(api):
    client, engine, _ = api
    first = client.get("/api/plans/jobs/poll-job")
    assert first.status_code == 200, first.text
    etag = first.headers["ETag"]
    assert etag.startswith('W/"')
    assert first.headers["Cache-Control"] == "private, no-cache"

    statements, listener = _counting(engine)
    try:
        again = client.get("/api/plans/jobs/poll-job", headers={"If-None-Match": etag})
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["ETag"] == etag
    # require_job_access's assignment read, then the fingerprint. It was 16-22.
    assert len(statements) <= 2, statements
    assert not [s for s in statements if s.lstrip().upper().startswith(_WRITES)], statements


def test_a_heartbeat_keeps_updated_at_and_the_etag_states_liveness(api):
    """CHANGED 2026-10-05 (HX F-G04). The heartbeat used to move the ETag
    through updated_at (onupdate) so the body's liveness stayed fresh (review
    P1): a running job answered a full 200 on every beat, and a worker that
    went silent wrote nothing, so its ETag froze on `live`. The beat now keeps
    updated_at (`updated_at = updated_at`) and the ETag carries liveness itself
    (tests/features/plan_generation/api/test_poll_and_queue_decrypt_nothing_they_do_not_show.py)."""
    _, engine, factory = api
    statements, listener = _counting(engine)
    try:
        with factory() as db:
            assert asyncio.run(SqlJobRepo(db).heartbeat(job_id="poll-job", worker_id="host:1:beef"))
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    (update,) = [s for s in statements if s.lstrip().upper().startswith("UPDATE")]
    assert "updated_at=plan_generation_jobs.updated_at" in update.replace(" ", ""), update


def test_a_changed_job_answers_200_with_a_new_etag(api):
    client, _, factory = api
    etag = client.get("/api/plans/jobs/poll-job").headers["ETag"]
    with factory() as db:
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "poll-job").update(
            {"progress_step": "author_grounded_rehabilitation_plan"}
        )
        db.commit()
    changed = client.get("/api/plans/jobs/poll-job", headers={"If-None-Match": etag})
    assert changed.status_code == 200
    assert changed.headers["ETag"] != etag
    assert changed.json()["progress_step"] == "author_grounded_rehabilitation_plan"


def test_an_in_flight_record_carries_server_time_and_a_poll_hint(api):
    client, _, factory = api
    body = client.get("/api/plans/jobs/poll-job").json()
    assert body["poll_after_ms"] == 2000
    assert datetime.fromisoformat(body["server_time"]).tzinfo is not None
    # C3 / F9: a poll in flight states the three phases.
    assert [(p["id"], p["state"]) for p in body["phases"]] == [
        ("understanding", "active"),
        ("constructing", "pending"),
        ("verifying", "pending"),
    ]
    with factory() as db:
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "poll-job").update(
            {"status": "failed", "error_code": "PROVIDER_TIMEOUT", "failure_class": "transient"}
        )
        db.commit()
    terminal = client.get("/api/plans/jobs/poll-job").json()
    assert "poll_after_ms" not in terminal
    assert "server_time" in terminal
    # The rewritten read keeps C3's backward-compatible failure fields.
    assert (terminal["failure_class"], terminal["outcome_kind"], terminal["retryable"]) == (
        "transient",
        "technical",
        True,
    )


def test_a_deploy_revalidates_a_cached_terminal_record(api, monkeypatch):
    """A terminal row never changes again, so the build salts its ETag: after a
    deploy, a browser's cached body gives way to the new build's projection
    (review P4). One build answers one ETag for one row."""
    client, _, factory = api
    settings = get_settings()
    monkeypatch.setattr(settings, "GIT_COMMIT_SHA", "build-a")
    with factory() as db:
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "poll-job").update(
            {"status": "failed", "error_code": "PROVIDER_TIMEOUT", "failure_class": "transient"}
        )
        db.commit()
    before = client.get("/api/plans/jobs/poll-job")
    etag = before.headers["ETag"]
    assert before.json()["retryable"] is True
    assert client.get("/api/plans/jobs/poll-job").headers["ETag"] == etag
    assert (
        client.get("/api/plans/jobs/poll-job", headers={"If-None-Match": etag}).status_code == 304
    )

    # The next deploy fixes the projection.
    monkeypatch.setattr(settings, "GIT_COMMIT_SHA", "build-b")
    monkeypatch.setattr(
        routes.generation_episode, "public_failure", lambda status, code: ("technical", False)
    )
    redeployed = client.get("/api/plans/jobs/poll-job", headers={"If-None-Match": etag})
    assert redeployed.status_code == 200
    assert redeployed.headers["ETag"] != etag
    assert redeployed.json()["retryable"] is False


def test_a_job_whose_manual_retries_are_spent_is_no_longer_retryable(api):
    """C5 allows two manual retries per job, and the record stops offering a
    third (P2-T5's deferred item). The count rides in the full read's SELECT,
    so an unchanged poll is still two statements."""
    client, engine, factory = api

    def retried_and_failed_again():
        with factory() as db:
            db.add(
                PlanGenerationEvent(
                    job_id="poll-job",
                    from_state="failed",
                    to_state="queued",
                    event_type=MANUAL_RETRY_EVENT,
                )
            )
            # Each retry runs the job again, and it fails again.
            db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "poll-job").update(
                {
                    "status": "failed",
                    "error_code": "PROVIDER_TIMEOUT",
                    "failure_class": "transient",
                    "attempt_count": PlanGenerationJob.attempt_count + 1,
                }
            )
            db.commit()

    retried_and_failed_again()
    assert client.get("/api/plans/jobs/poll-job").json()["retryable"] is True
    retried_and_failed_again()
    spent = client.get("/api/plans/jobs/poll-job")
    assert (spent.json()["outcome_kind"], spent.json()["retryable"]) == ("technical", False)

    statements, listener = _counting(engine)
    try:
        again = client.get(
            "/api/plans/jobs/poll-job", headers={"If-None-Match": spent.headers["ETag"]}
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert again.status_code == 304
    assert len(statements) <= 2, statements


def test_polling_a_long_queued_job_writes_nothing(api):
    """Reap-on-read is gone: the sweep owns recovery, and a read never writes."""
    client, engine, factory = api
    with factory() as db:
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "poll-job").update(
            {
                "status": "queued",
                "worker_id": None,
                "heartbeat_at": None,
                "created_at": datetime.now(timezone.utc) - timedelta(hours=1),
            }
        )
        db.commit()
    statements, listener = _counting(engine)
    try:
        response = client.get("/api/plans/jobs/poll-job")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert response.status_code == 200 and response.json()["status"] == "queued"
    assert not [s for s in statements if s.lstrip().upper().startswith(_WRITES)], statements


# The full read (200): require_job_access's assignment read, the fingerprint,
# the record with its retry count and latest retry floor, and the ledger.
_FULL_READ_PURPOSES = (
    ("job access", "SELECT plan_generation_jobs.patient_id AS"),
    ("etag fingerprint", "SELECT plan_generation_jobs.status AS"),
    ("job and correlated retry metadata", "SELECT plan_generation_jobs.id AS"),
    # DB-2: each checkpoint entry's plaintext state, in one statement; it
    # replaces decrypting the whole checkpoint document on every poll.
    ("checkpoint entry states", "SELECT plan_generation_checkpoint_entries.entry_key AS"),
    ("single physical call ledger read", "SELECT plan_generation_calls.id AS"),
    ("durable clinical stage events", "SELECT plan_generation_events.id AS"),
    ("legacy stage contract fallback", "SELECT plan_generation_events.meta AS"),
)


def _assert_full_read_purposes(statements, *, legacy_stage_fallback=True):
    purposes = _FULL_READ_PURPOSES if legacy_stage_fallback else _FULL_READ_PURPOSES[:-1]
    assert len(statements) == len(purposes), statements
    for statement, (purpose, prefix) in zip(statements, purposes):
        assert " ".join(statement.split()).startswith(prefix), (purpose, statement)


def test_a_full_read_scopes_the_phases_to_the_current_episode_at_no_extra_statement(api):
    """The latest manual retry's call floor (C2) rides in the record's SELECT and
    the ledger rows are read once and summed twice: every episode's durations
    for `stage_timeline` (C3, unchanged), this episode's for `phases`."""
    client, engine, factory = api
    t0 = datetime(2026, 9, 8, 2, 49, 25, tzinfo=timezone.utc)
    with factory() as db:
        for stage, start, end in (
            ("assess_patient_context", 0, 30),
            ("author_grounded_rehabilitation_plan", 35, 200),
            ("verify_complete_artifact", 205, 260),
        ):
            db.add(
                PlanGenerationCall(
                    job_id="poll-job",
                    stage=stage,
                    started_at=t0 + timedelta(seconds=start),
                    ended_at=t0 + timedelta(seconds=end),
                    outcome="completed",
                )
            )
        db.flush()
        floors = [row.id for row in db.query(PlanGenerationCall.id).order_by(PlanGenerationCall.id)]
        # Two retries: the latest one's floor is the episode's.
        for retry, floor in ((1, floors[0]), (2, floors[-1])):
            db.add(
                PlanGenerationEvent(
                    job_id="poll-job",
                    from_state="failed",
                    to_state="queued",
                    event_type=MANUAL_RETRY_EVENT,
                    meta={"retry": retry, CALL_FLOOR_KEY: floor},
                )
            )
        # The second retry is re-authoring.
        db.add(
            PlanGenerationCall(
                job_id="poll-job",
                stage="author_grounded_rehabilitation_plan",
                started_at=t0 + timedelta(seconds=400),
            )
        )
        db.query(PlanGenerationJob).filter(PlanGenerationJob.id == "poll-job").update(
            {"progress_step": "author_grounded_rehabilitation_plan"}
        )
        db.commit()

    statements, listener = _counting(engine)
    try:
        body = client.get("/api/plans/jobs/poll-job").json()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    _assert_full_read_purposes(statements)
    assert [(row["stage"], row["calls"]) for row in body["stage_timeline"]] == [
        ("assess_patient_context", 1),
        ("author_grounded_rehabilitation_plan", 2),
        ("verify_complete_artifact", 1),
    ]
    assert [phase["state"] for phase in body["phases"]] == ["done", "active", "pending"]


def test_recorded_clinical_stages_need_no_legacy_contract_fallback_read(api):
    client, engine, factory = api
    with factory() as db:
        db.add(
            PlanGenerationEvent(
                job_id="poll-job",
                from_state="running",
                to_state="running",
                event_type="clinical_stage",
                meta={"stage": "prepare_case", "state": "active"},
            )
        )
        db.commit()
    statements, listener = _counting(engine)
    try:
        response = client.get("/api/plans/jobs/poll-job")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert response.status_code == 200
    _assert_full_read_purposes(statements, legacy_stage_fallback=False)
    assert response.json()["clinical_stages"][0]["state"] == "active"

def test_queued_configuration_hold_is_visible_and_invalidates_cache(api, monkeypatch):
    from app.features.plan_generation.infrastructure import configured_policy
    client, _, factory = api
    with factory() as db:
        row = db.query(PlanGenerationJob).filter_by(id='poll-job').one()
        row.status='queued';row.progress_step='queued';db.commit()
    monkeypatch.setattr(configured_policy, 'generation_policy_condition', lambda: {'ok':False,'status':'approval_required'})
    first=client.get('/api/plans/jobs/poll-job')
    assert first.status_code==200
    assert first.json().get('configuration_hold')=='clinical_policy_approval_required'
    assert client.get('/api/plans/jobs/poll-job',headers={'If-None-Match':first.headers['ETag']}).status_code==304
    monkeypatch.setattr(configured_policy, 'generation_policy_condition', lambda: {'ok':True,'status':'configured'})
    second=client.get('/api/plans/jobs/poll-job',headers={'If-None-Match':first.headers['ETag']})
    assert second.status_code==200
    assert second.json().get('configuration_hold') is None
    assert second.headers['ETag']!=first.headers['ETag']
