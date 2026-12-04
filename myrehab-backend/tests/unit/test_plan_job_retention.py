"""Unit tests for the plan-generation-job retention service.

Runs on in-memory SQLite (no Postgres / app config needed). A local model
mirrors the columns ``cleanup_plan_generation_jobs`` reads; the function under
test is monkeypatched onto it so the REAL service logic is exercised.

Policy proven here:
  * approved/rejected/failed/cancelled older than terminal_days  -> deleted
  * succeeded older than abandoned_draft_days                    -> deleted
  * succeeded younger than abandoned_draft_days                  -> kept (resumable)
  * queued/running/approving                                     -> never deleted
  * NULL terminal timestamp falls back to created_at            -> still purged
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import Column, DateTime, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

import app.services.plan_job_retention as retention
from tests.fixture_schema import create_tables

Base = declarative_base()


class _Job(Base):
    """Local mirror of plan_generation_jobs (only the columns retention reads)."""

    __tablename__ = "plan_generation_jobs"

    id = Column(String(36), primary_key=True)
    status = Column(String(20), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejected_at = Column(DateTime(timezone=True), nullable=True)


NOW = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)


def _d(n: int) -> datetime:
    return NOW - timedelta(days=n)


@pytest.fixture
def db(monkeypatch):
    # Point the service at our local model so it runs against SQLite.
    monkeypatch.setattr(retention, "PlanGenerationJob", _Job)
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    create_tables(engine, (retention.PlanGenerationMedia.__table__, retention.RehabPlan.__table__, retention.PlanExercise.__table__))
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _seed(db):
    rows = [
        # id, status, created, completed, approved, rejected
        ("old_approved", "approved", _d(200), _d(200), _d(199), None),
        ("new_approved", "approved", _d(10), _d(10), _d(9), None),
        ("old_rejected", "rejected", _d(200), _d(200), None, _d(199)),
        ("new_rejected", "rejected", _d(5), _d(5), None, _d(5)),
        ("old_failed", "failed", _d(150), _d(150), None, None),
        ("new_failed", "failed", _d(2), _d(2), None, None),
        ("old_cancelled", "cancelled", _d(120), _d(120), None, None),
        ("new_cancelled", "cancelled", _d(1), _d(1), None, None),
        ("old_succeeded", "succeeded", _d(200), _d(200), None, None),
        ("mid_succeeded", "succeeded", _d(100), _d(100), None, None),
        ("new_succeeded", "succeeded", _d(3), _d(3), None, None),
        ("queued_old", "queued", _d(300), None, None, None),
        ("running_old", "running", _d(300), None, None, None),
        ("approving_old", "approving", _d(300), None, None, None),
        ("approved_nullts", "approved", _d(200), None, None, None),
    ]
    for r in rows:
        db.add(
            _Job(
                id=r[0],
                status=r[1],
                created_at=r[2],
                completed_at=r[3],
                approved_at=r[4],
                rejected_at=r[5],
            )
        )
    db.commit()


def _ids(db):
    return {r.id for r in db.query(_Job).all()}


def test_status_aware_deletion(db):
    _seed(db)
    before = _ids(db)
    res = retention.cleanup_plan_generation_jobs(
        db, terminal_days=90, abandoned_draft_days=180, now=NOW
    )
    after = _ids(db)
    deleted = before - after

    assert deleted == {
        "old_approved",
        "old_rejected",
        "old_failed",
        "old_cancelled",
        "old_succeeded",
        "approved_nullts",
    }
    assert after == {
        "new_approved",
        "new_rejected",
        "new_failed",
        "new_cancelled",
        "mid_succeeded",
        "new_succeeded",
        "queued_old",
        "running_old",
        "approving_old",
    }
    assert res["deleted_total"] == 6
    assert res["deleted_terminal"] == 5
    assert res["deleted_abandoned_drafts"] == 1


def test_in_flight_never_deleted(db):
    _seed(db)
    retention.cleanup_plan_generation_jobs(
        db, terminal_days=1, abandoned_draft_days=1, now=NOW
    )
    after = _ids(db)
    # Even with the most aggressive thresholds, in-flight rows survive.
    assert {"queued_old", "running_old", "approving_old"} <= after


def test_resumable_draft_kept_until_abandoned(db):
    _seed(db)
    retention.cleanup_plan_generation_jobs(
        db, terminal_days=90, abandoned_draft_days=180, now=NOW
    )
    after = _ids(db)
    assert "mid_succeeded" in after  # 100d < 180d -> still resumable
    assert "old_succeeded" not in after  # 200d > 180d -> abandoned, purged


def test_null_timestamp_falls_back_to_created_at(db):
    _seed(db)
    retention.cleanup_plan_generation_jobs(
        db, terminal_days=90, abandoned_draft_days=180, now=NOW
    )
    assert "approved_nullts" not in _ids(db)


def test_idempotent_second_run_deletes_nothing(db):
    _seed(db)
    retention.cleanup_plan_generation_jobs(
        db, terminal_days=90, abandoned_draft_days=180, now=NOW
    )
    res2 = retention.cleanup_plan_generation_jobs(
        db, terminal_days=90, abandoned_draft_days=180, now=NOW
    )
    assert res2["deleted_total"] == 0


def test_validation_terminal_days_min(db):
    with pytest.raises(ValueError):
        retention.cleanup_plan_generation_jobs(
            db, terminal_days=0, abandoned_draft_days=180, now=NOW
        )


def test_validation_abandoned_ge_terminal(db):
    with pytest.raises(ValueError):
        retention.cleanup_plan_generation_jobs(
            db, terminal_days=90, abandoned_draft_days=30, now=NOW
        )


def test_batch_limit_bounds_deletion(db):
    _seed(db)
    # 6 rows are deletable; batch_limit=2 caps this run at 2.
    res = retention.cleanup_plan_generation_jobs(
        db, terminal_days=90, abandoned_draft_days=180, batch_limit=2, now=NOW
    )
    assert res["deleted_total"] == 2
