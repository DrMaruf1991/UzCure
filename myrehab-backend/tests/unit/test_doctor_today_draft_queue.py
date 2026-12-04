"""Reproduce succeeded staging drafts missing from Today, using real SQL."""

from datetime import timedelta

import pytest
from sqlalchemy import Column, MetaData, Table, create_engine
from sqlalchemy.orm import Session

from app.models.doctor_patient import DoctorPatient
from app.models.message import Message
from app.models.notification import Notification
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.services.doctor_today import _plan_review_items, build_doctor_today

@pytest.fixture
def queue_db(now_utc):
    """(db, tables, now): `now` is the test's instant (`now_utc`), read when the test runs, never at import."""
    engine = create_engine("sqlite:///:memory:")
    metadata = MetaData()
    # Actual column types/query, without unrelated FK fixtures or live data.
    for model in (RehabPlan, PlanGenerationJob, PlanGenerationEpisode, Notification, DoctorPatient, Message):
        Table(
            model.__tablename__,
            metadata,
            *[Column(c.name, c.type, primary_key=c.primary_key) for c in model.__table__.columns],
        )
    metadata.create_all(engine)
    with Session(engine) as db:
        yield db, metadata.tables, now_utc
    engine.dispose()


def job(world, identity="draft", **overrides):
    db, tables, now = world
    data = {
        "id": identity,
        "patient_id": 1,
        "clinic_id": 1,
        "doctor_id": 7,
        "status": "succeeded",
        "created_at": now,
        "result_json": {"phases": []},
        "edit_count": 3,
    }
    data.update(overrides)
    db.execute(tables["plan_generation_jobs"].insert().values(**data))


def plan(world, identity=10, **overrides):
    db, tables, now = world
    data = {
        "id": identity,
        "patient_id": 1,
        "clinic_id": 1,
        "doctor_id": 7,
        "status": "draft",
        "is_current_version": True,
        "created_at": now,
        "is_approved": False,
    }
    data.update(overrides)
    db.execute(tables["rehab_plans"].insert().values(**data))


def reviews(world):
    return _plan_review_items(world[0], patient_ids=[1], clinic_id=1, doctor_user_id=7)


def test_succeeded_draft_is_reviewable_without_persisting_a_rehab_plan(queue_db):
    job(queue_db)
    rows = build_doctor_today(queue_db[0], doctor_user_id=7, clinic_id=1, patient_ids=[1])[
        "blocks"
    ]["plan_reviews"]
    assert len(rows) == 1
    assert rows[0]["source"] == "plan_job"
    assert rows[0]["deep_link"] == "/plans/jobs/draft"
    assert rows[0]["context"]["edit_count"] == 3
    assert queue_db[0].query(RehabPlan).count() == 0


def test_scope_and_terminal_dispositions_fail_closed(queue_db, now_utc):
    job(queue_db, "valid")
    for identity, extra in [
        ("other-clinic", {"clinic_id": 2}),
        ("unassigned", {"patient_id": 2}),
        ("other-owner", {"doctor_id": 8}),
        ("unbound", {"patient_id": None}),
        ("approved", {"approved_at": now_utc}),
        ("rejected", {"rejected_at": now_utc}),
        ("running", {"status": "running"}),
        ("failed", {"status": "failed"}),
        ("approving", {"status": "approving"}),
        ("missing-result", {"result_json": None}),
    ]:
        job(queue_db, identity, **extra)
    assert [r["id"] for r in reviews(queue_db)] == ["valid"]


def test_linked_versions_deduplicate_and_retired_or_approved_plans_stay_out(queue_db, now_utc):
    plan(queue_db, 10)
    job(queue_db, "linked", plan_id=10)
    plan(queue_db, 11, status="approved", is_approved=True)
    job(queue_db, "already-approved", plan_id=11)
    plan(queue_db, 12, is_current_version=False)
    job(queue_db, "retired", plan_id=12)
    plan(queue_db, 13, clinic_id=2)
    job(queue_db, "wrong-link-scope", plan_id=13)
    plan(queue_db, 14, created_at=now_utc - timedelta(days=1))
    rows = reviews(queue_db)
    assert [(r["source"], r["id"]) for r in rows] == [("plan", 14), ("plan_job", "linked")]


def test_shared_limit_preserves_oldest_pending_work_and_empty_assignment(queue_db, now_utc):
    for i in range(25):
        job(queue_db, str(i), created_at=now_utc + timedelta(seconds=i))
    plan(queue_db, 99, created_at=now_utc - timedelta(days=1))
    assert len(reviews(queue_db)) == 20
    assert reviews(queue_db)[0]["id"] == 99
    assert _plan_review_items(queue_db[0], patient_ids=[], clinic_id=1, doctor_user_id=7) == []


def test_duplicate_linked_jobs_use_latest_revision_before_applying_limit(queue_db, now_utc):
    plan(queue_db, 10)
    for i in range(25):
        job(queue_db, f"linked-{i}", plan_id=10, created_at=now_utc + timedelta(seconds=i))
    job(queue_db, "unlinked", created_at=now_utc + timedelta(seconds=30))
    assert [r["id"] for r in reviews(queue_db)] == ["linked-24", "unlinked"]
