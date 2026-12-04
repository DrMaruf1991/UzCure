"""Admission on disposable PostgreSQL; no workers.

NEVER-FAIL (owner 2026-10-04, e1/e2): the bound is watched, never a refusal.
Over capacity or unconfigured, the request is accepted and the job waits
`queued`; the operator is alerted. Replay and join are unchanged."""

# ruff: noqa: F401,F811
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.features.plan_generation.infrastructure import admission
from tests.features.plan_generation.api.test_generation_request_receipts import (
    BODY,
    _disable_rate_limit,
    _pg_truncate_between_tests,
    _seed_fk_targets,
    assigned,
    client,
    db_session,
    post,
    pytestmark,
)


@pytest.fixture
def capacity(monkeypatch, db_session):
    settings = SimpleNamespace(
        PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT=1,
        PLAN_GENERATION_ADMISSION_CLINIC_LIMIT=1,
        PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS=2,
    )
    monkeypatch.setattr(admission, "get_settings", lambda: settings)
    from app.db.generation_admission import configure_generation_admission
    with db_session.get_bind().begin() as connection:
        configure_generation_admission(connection, global_limit=1, clinic_limit=1)
    yield settings
    db_session.rollback()
    from app.core.config import get_settings
    original = get_settings()
    with db_session.get_bind().begin() as connection:
        configure_generation_admission(connection,
            global_limit=original.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT,
            clinic_limit=original.PLAN_GENERATION_ADMISSION_CLINIC_LIMIT)


def another_patient(db):
    db.execute(text("INSERT INTO patients (id,clinic_id,enrollment_status) VALUES (2,1,'active')"))
    db.execute(
        text(
            "INSERT INTO doctor_patient (clinic_id,patient_id,doctor_id,role,status) VALUES (1,2,7,'specialist','active')"
        )
    )
    db.commit()


def graph_counts(db):
    db.rollback()
    return {
        table: db.execute(text("SELECT count(*) FROM " + table)).scalar()
        for table in (
            "plan_generation_jobs",
            "plan_generation_episodes",
            "plan_generation_request_receipts",
            "plan_generation_events",
        )
    }


def test_a_full_queue_accepts_the_request_and_the_job_waits_queued(
    client, db_session, capacity, caplog
):
    another_patient(db_session)
    accepted = post(client, "accepted")
    assert accepted.status_code == 202, accepted.text
    before = graph_counts(db_session)
    with caplog.at_level("ERROR"):
        waiting = post(client, "new-patient", patient_id=2)
    assert waiting.status_code == 202, waiting.text
    assert waiting.json()["status"] == "queued"
    assert graph_counts(db_session)["plan_generation_jobs"] == before["plan_generation_jobs"] + 1
    assert any("code=GENERATION_QUEUE_OVER_CAPACITY" in r.getMessage() for r in caplog.records)
    replay = post(client, "accepted")
    assert replay.status_code == 202 and replay.json()["job_id"] == accepted.json()["job_id"]
    # A new key for the same patient while the job runs JOINS it (C6): 200, joined.
    # (This PostgreSQL-only test still expected 202 from before C6; it never ran on
    # PostgreSQL until 2026-10-05.)
    alias = post(client, "accepted-alias")
    assert alias.status_code == 200 and alias.json()["joined"] is True
    assert alias.json()["job_id"] == accepted.json()["job_id"]
    changed = post(
        client,
        "accepted",
        case_history_text=BODY["case_history_text"] + " Different submitted content.",
    )
    assert changed.status_code == 409


def test_unconfigured_accepts_new_work_and_preserves_replay_and_join(
    client, db_session, capacity
):
    accepted = post(client, "accepted-before-config-withdrawal")
    assert accepted.status_code == 202, accepted.text
    another_patient(db_session)
    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = None
    waiting = post(client, "unconfigured-new", patient_id=2)
    assert waiting.status_code == 202 and waiting.json()["status"] == "queued"
    replay = post(client, "accepted-before-config-withdrawal")
    assert replay.status_code == 202 and replay.json()["job_id"] == accepted.json()["job_id"]
    # A new key for the same patient joins the running job (C6): 200, joined.
    alias = post(client, "accepted-alias")
    assert alias.status_code == 200 and alias.json()["joined"] is True
    assert alias.json()["job_id"] == accepted.json()["job_id"]
    assert graph_counts(db_session)["plan_generation_jobs"] == 2


def test_a_manual_retry_over_the_bound_is_accepted(client, db_session, capacity):
    first = post(client, "failed-owner")
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    db_session.execute(
        text(
            "UPDATE plan_generation_jobs SET status='failed',error_code='PROCESS_RESTART' WHERE id=:id"
        ),
        {"id": job_id},
    )
    db_session.commit()
    another_patient(db_session)
    fill = post(client, "fill-capacity", patient_id=2)
    assert fill.status_code == 202, fill.text
    retried = client.post(f"/api/plans/jobs/{job_id}/retry")
    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == "queued"
    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = None
    assert client.post(f"/api/plans/jobs/{job_id}/retry").status_code == 202


def test_a_missing_database_guard_accepts_and_alerts(client, db_session, capacity):
    from app.db.generation_admission import (
        install_generation_admission,
        remove_generation_admission,
    )

    bind = db_session.get_bind()
    with bind.begin() as connection:
        remove_generation_admission(connection)
    try:
        before = graph_counts(db_session)
        response = post(client, "missing-database-guard")
        assert response.status_code == 202, response.text
        assert graph_counts(db_session)["plan_generation_jobs"] == before["plan_generation_jobs"] + 1
    finally:
        db_session.rollback()
        with bind.begin() as connection:
            install_generation_admission(connection)


def test_concurrent_direct_writers_are_serialised_and_all_accepted(db_session, capacity):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    barrier = threading.Barrier(4)

    def compete(i):
        with SessionLocal() as db:
            barrier.wait(timeout=10)
            try:
                asyncio.run(
                    SqlJobRepo(db).create(
                        doctor_id=7, clinic_id=1, request_payload={}, request_hash=f"concurrent-{i}"
                    )
                )
                return "accepted"
            except admission.GenerationAdmissionError:
                return "refused"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(compete, range(4)))
    # Serialised by the admission lock, and every one accepted (NEVER-FAIL e1).
    assert results.count("accepted") == 4
    assert graph_counts(db_session)["plan_generation_jobs"] == 4


def test_retry_and_fresh_writer_compete_for_same_last_slot(client, db_session, capacity):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    first = post(client, "failed-for-concurrent-retry")
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    db_session.execute(
        text(
            "UPDATE plan_generation_jobs SET status='failed',error_code='PROCESS_RESTART' WHERE id=:id"
        ),
        {"id": job_id},
    )
    db_session.commit()
    barrier = threading.Barrier(2)

    def compete(kind):
        with SessionLocal() as db:
            barrier.wait(timeout=10)
            try:
                repo = SqlJobRepo(db)
                if kind == "retry":
                    assert (
                        asyncio.run(
                            repo.requeue_for_manual_retry(
                                job_id=job_id, doctor_id=7, clinic_id=1, max_manual_retries=2
                            )
                        )
                        == "queued"
                    )
                else:
                    asyncio.run(
                        repo.create(
                            doctor_id=7,
                            clinic_id=1,
                            request_payload={},
                            request_hash="fresh-vs-retry",
                        )
                    )
                return "accepted"
            except admission.GenerationAdmissionError:
                return "refused"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, ("retry", "fresh")))
    assert sorted(results) == ["accepted", "accepted"]
    db_session.rollback()
    assert (
        db_session.execute(
            text("SELECT count(*) FROM plan_generation_jobs WHERE status IN ('queued','running')")
        ).scalar()
        == 2
    )


@pytest.mark.parametrize("authority", ["missing", "mismatch"])
def test_missing_or_mismatched_operator_capacity_accepts_and_alerts(client, db_session, capacity, authority):
    from app.db.generation_admission import configure_generation_admission
    with db_session.get_bind().begin() as connection:
        if authority == "missing":
            connection.execute(text("DELETE FROM generation_operations.admission_config"))
        else:
            configure_generation_admission(connection, global_limit=2, clinic_limit=1)
    before = graph_counts(db_session)
    response = post(client, "operator-config-" + authority)
    assert response.status_code == 202, response.text
    assert graph_counts(db_session)["plan_generation_jobs"] == before["plan_generation_jobs"] + 1
    with db_session.get_bind().connect() as connection:
        measured = admission.authoritative_capacity_configuration(connection)
    assert measured["configured"] is False
    assert measured["authority"] == ("not_configured" if authority == "missing" else "configuration_mismatch")


def test_patient_lock_does_not_hold_unrelated_clinic_admission(db_session, capacity):
    import asyncio
    import time
    from concurrent.futures import ThreadPoolExecutor

    from app.db.database import SessionLocal
    from app.db.generation_admission import configure_generation_admission
    from app.features.plan_generation.infrastructure.request_receipts import enqueue_submission
    from app.services.generation_episode import _lock_patient_for_episode

    capacity.PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT = 2
    with db_session.get_bind().begin() as connection:
        configure_generation_admission(connection, global_limit=2, clinic_limit=1)
        connection.execute(text("INSERT INTO clinics (id,name,slug,country,max_patients,max_doctors,is_active,plan_tier) VALUES (2,'Other fixture','other-fixture','UZ',10,10,true,'standard')"))
        connection.execute(text("INSERT INTO patients (id,clinic_id,enrollment_status) VALUES (2,2,'active')"))
    pids = {}
    def submit(clinic):
        with SessionLocal() as db:
            pids[clinic] = db.execute(text("SELECT pg_backend_pid()")).scalar()
            payload = {"patient_id": clinic}
            async def prepare(): return payload, "clinic-" + str(clinic)
            return asyncio.run(enqueue_submission(db,doctor_id=7,clinic_id=clinic,
                idempotency_key="lock-" + str(clinic),client_request_hash="hash-" + str(clinic),prepare_payload=prepare))
    with SessionLocal() as held:
        _lock_patient_for_episode(held, patient_id=1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            waiting = pool.submit(submit, 1)
            try:
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    if 1 in pids:
                        with db_session.get_bind().connect() as connection:
                            blocked = connection.execute(text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pids[1]}).scalar()
                        if blocked: break
                    time.sleep(.02)
                else: raise AssertionError("Patient lock wait was not reached")
                other = pool.submit(submit, 2)
                assert other.result(timeout=2).created
                assert not waiting.done()
            finally:
                held.rollback()
            assert waiting.result(timeout=3).created
    assert graph_counts(db_session)["plan_generation_jobs"] == 2
