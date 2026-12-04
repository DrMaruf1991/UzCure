"""HX F-06, L-36, F-07, L-35, F-08, F-G04: the poll and the queue read only what they show.

* F-G04  The poll's ETag named `updated_at`, which every worker heartbeat moved
         (onupdate), so a running job answered a full 200 on each beat. Worse, a
         worker that went silent wrote nothing, so the ETag froze and a browser
         holding it kept a `live` body for a job nothing was running.
* F-08   A finished plan (succeeded/approved) was decrypted, and its registry media
         re-read, before a 304 could answer: every unchanged poll of a finished
         plan paid one whole-result decryption.
* L-36   The job queue decrypted every row's whole result (up to 100 a page) to read
         the escalation level.

SQLite, the real routes and repository; decryptions counted at the column type.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.core.encryption import EncryptedJSON
from app.core.registry_media_authority import exercise_content_fingerprint
from sqlalchemy import ARRAY
from app.models.exercise_library import ExerciseLibrary
from app.db.database import get_db
from app.features.plan_generation.api.routes import router
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS
from app.models.doctor_patient import DoctorPatient
from app.models.notification import (
    Notification,
    NotificationCoalesceQueue,
    NotificationDedupKey,
    NotificationDigestQueue,
    NotificationPreference,
)
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables

WORKER = "host:1:beef"
RESULT = {
    "verdict": "proceed",
    "escalation_level": "escalated",
    "phases": [],
    "__meta": {
        "verdict": "proceed",
        "escalation_level": "escalated",
        "safety": {"media_bindings": [{"registry_id": "EX_1"}]},
    },
}


VIDEO = "https://v/1.mp4"
SHA = "a" * 64


def _review(status: str) -> dict:
    row = SimpleNamespace(exercise_id="EX_1", canonical_name="Sit to stand", display_name=None,
                          instructions=None)
    return {
        "status": status, "reviewed_by": "dr-1", "reviewed_at": "2026-10-01T10:00:00+00:00",
        "content_sha256": SHA, "video_url": VIDEO,
        "exercise_fingerprint": exercise_content_fingerprint(row), "reason": "not this exercise",
    }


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
            DoctorPatient.__table__,
            *(m.__table__ for m in (Notification, NotificationPreference, NotificationCoalesceQueue,
                                    NotificationDigestQueue, NotificationDedupKey)),
        ],
    )
    with engine.begin() as conn:
        # The registry table with the model's columns; its PostgreSQL ARRAY
        # columns are TEXT here (never read by the media authority).
        dialect = engine.dialect
        columns = ", ".join(
            f"{c.name} {'TEXT' if isinstance(c.type, ARRAY) else c.type.compile(dialect=dialect)}"
            for c in ExerciseLibrary.__table__.columns
        )
        conn.execute(text(f"CREATE TABLE exercise_library ({columns})"))
        conn.execute(text(
            "INSERT INTO exercise_library (id, exercise_id, canonical_name, specialty, video_status, "
            "video_url, video_content_sha256, video_content_review) VALUES (1, 'EX_1', 'Sit to stand', "
            "'ortho', 'verified', :url, :sha, :review)"
        ), {"url": VIDEO, "sha": SHA, "review": json.dumps(_review("approved"))})
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(id=7, role="doctor")
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    yield TestClient(app), engine, factory
    engine.dispose()


def _job(factory, job_id: str, status: str, **kw) -> None:
    with factory() as db:
        db.add(PlanGenerationJob(
            id=job_id, doctor_id=7, clinic_id=11, patient_id=None,
            request_payload={"output_language": "en"}, request_hash=job_id,
            status=status, progress_step=kw.pop("progress_step", status), **kw,
        ))
        db.commit()


def _finished(factory, job_id: str) -> None:
    """A plan finished through the real result writer."""
    _job(factory, job_id, "running", worker_id=WORKER, attempt_count=1,
         heartbeat_at=datetime.now(timezone.utc))
    with factory() as db:
        assert asyncio.run(SqlJobRepo(db).mark_succeeded(job_id=job_id, result=RESULT, worker_id=WORKER))


@pytest.fixture
def decryptions(monkeypatch):
    seen: list[int] = []
    original = EncryptedJSON.process_result_value

    def counting(self, value, dialect):
        if value is not None:
            seen.append(1)
        return original(self, value, dialect)

    monkeypatch.setattr(EncryptedJSON, "process_result_value", counting)
    return seen


# ── F-G04 ────────────────────────────────────────────────────────────────


def test_a_heartbeat_keeps_an_unchanged_running_job_a_304(api):
    client, engine, factory = api
    _job(factory, "beat", "running", worker_id=WORKER, heartbeat_at=datetime.now(timezone.utc))
    marker = "2026-01-01 00:00:00"
    with engine.begin() as conn:
        conn.execute(text("UPDATE plan_generation_jobs SET updated_at = :m WHERE id = 'beat'"),
                     {"m": marker})
    etag = client.get("/api/plans/jobs/beat").headers["ETag"]
    with factory() as db:
        assert asyncio.run(SqlJobRepo(db).heartbeat(job_id="beat", worker_id=WORKER))

    with engine.connect() as conn:
        stored = conn.execute(
            text("SELECT updated_at FROM plan_generation_jobs WHERE id = 'beat'")
        ).scalar()
    assert str(stored).startswith(marker), "the beat moved the poll's change marker"
    again = client.get("/api/plans/jobs/beat", headers={"If-None-Match": etag})
    assert again.status_code == 304, "a beat is not a change the doctor can see"


def test_a_worker_that_goes_silent_revalidates_to_stuck(api):
    client, engine, factory = api
    _job(factory, "silent", "running", worker_id=WORKER, heartbeat_at=datetime.now(timezone.utc))
    first = client.get("/api/plans/jobs/silent")
    assert first.json()["liveness"] == "live"
    # The worker dies: nothing writes the row again. Its last beat ages past the
    # stale threshold (the row itself, updated_at included, is untouched).
    old = datetime.now(timezone.utc) - timedelta(seconds=HEARTBEAT_STALE_SECONDS + 5)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE plan_generation_jobs SET heartbeat_at = :old WHERE id = 'silent'"),
            {"old": old.replace(tzinfo=None).isoformat(sep=" ")},
        )

    later = client.get("/api/plans/jobs/silent", headers={"If-None-Match": first.headers["ETag"]})
    assert later.status_code == 200, "a frozen ETag kept a dead job 'live' in the browser"
    assert later.json()["liveness"] == "stuck"


# ── F-08 ─────────────────────────────────────────────────────────────────


def test_a_finished_plan_answers_an_unchanged_poll_without_decrypting(api, decryptions):
    client, _, factory = api
    _finished(factory, "done")
    etag = client.get("/api/plans/jobs/done").headers["ETag"]
    decryptions.clear()

    again = client.get("/api/plans/jobs/done", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert decryptions == [], "the finished plan was decrypted to answer 304"


def test_a_registry_review_change_still_revalidates_a_finished_plan(api):
    client, engine, factory = api
    _finished(factory, "media")
    etag = client.get("/api/plans/jobs/media").headers["ETag"]
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE exercise_library SET video_content_review = :r WHERE exercise_id = 'EX_1'"
        ), {"r": json.dumps(_review("rejected"))})

    again = client.get("/api/plans/jobs/media", headers={"If-None-Match": etag})
    assert again.status_code == 200, "a revoked review must reach a cached finished plan"
    assert again.headers["ETag"] != etag


# ── L-36 ─────────────────────────────────────────────────────────────────


def test_the_queue_decrypts_no_result_it_does_not_show(api, decryptions):
    _, _, factory = api
    for n in range(5):
        _job(factory, f"q{n}", "running", worker_id=WORKER, attempt_count=1,
             heartbeat_at=datetime.now(timezone.utc))
        with factory() as db:
            assert asyncio.run(
                SqlJobRepo(db).mark_succeeded(job_id=f"q{n}", result=RESULT, worker_id=WORKER)
            )
    decryptions.clear()

    with factory() as db:
        items, total, _ = asyncio.run(SqlJobRepo(db).list_for_doctor(doctor_id=7, clinic_id=11))

    assert total == 5
    assert {(i.verdict, i.escalation_level) for i in items} == {("proceed", "escalated")}
    assert decryptions == [], f"{len(decryptions)} decryptions for a page of 5"


def test_a_row_stored_before_the_plain_level_still_shows_it(api):
    _, engine, factory = api
    _job(factory, "legacy", "succeeded", result_json=RESULT)
    with engine.begin() as conn:
        conn.execute(text("UPDATE plan_generation_jobs SET escalation_level = NULL"))
    with factory() as db:
        [item], _, _ = asyncio.run(SqlJobRepo(db).list_for_doctor(doctor_id=7, clinic_id=11))
    assert item.escalation_level == "escalated"
