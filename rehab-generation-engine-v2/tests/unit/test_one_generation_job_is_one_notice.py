"""One generation job is one notice for its doctor (ROOT-LEDGER S3).

Staging 2026-10-11 (staging-probes/S3-engine/before.txt): each of 6 jobs held two unresolved
notices - plan_pending_approval/high under `job:<id>` and plan_requires_review/critical under
`job:<id>:safety_gate` - 12 actionable items for 6 jobs, and the technical stop 61560468 among
them was "plan ready". EARLIEST BAD STATE: generation_notifications.queue_completion_notices
built a list of two events for an escalated job, each with its own dedup key.
INVARIANT: one row per (recipient, job) under the key `job:<id>`; its kind is what the run
reached; a stronger statement about the same job upgrades that row in place.

Real SqlJobRepo.mark_succeeded and the real router on the SQLite test database.
"""
from __future__ import annotations

import asyncio

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.notification import Notification
from app.services import generation_notifications as gn
from tests.unit.test_generation_notices_follow_the_job import _DID, _seed, db  # noqa: F401

_ESCALATED = {"__meta": {"escalation_level": "escalated",
                         "escalation_reasons": [{"code": "acute_activation_review", "count": 1}]}}
_QUOTA_STOP = {"verdict": "technical_interruption", "phases": [],
               "__meta": {"escalation_level": "escalated",
                          "safety": {"doctor_draft": {"cause": dd.AI_REQUEST_FAILED}}}}


def _rows(db, job_id):  # noqa: F811
    db.expire_all()
    return [(n.notification_type, n.priority, n.dedup_key, n.template_key)
            for n in db.query(Notification).filter(Notification.user_id == _DID)
            if job_id in (n.dedup_key or "")]


def _succeed(db, job_id, result):  # noqa: F811
    _seed(db, job_id, "running", worker_id=get_worker_id(), attempt_count=1)
    assert asyncio.run(SqlJobRepo(db).mark_succeeded(job_id=job_id, result=result))


def test_an_escalated_job_has_one_notice_at_its_strongest_severity(db):  # noqa: F811
    _succeed(db, "s3-one-0001", _ESCALATED)
    assert _rows(db, "s3-one-0001") == [
        ("plan_requires_review", "critical", "job:s3-one-0001", "plan_requires_review")]


def test_a_technical_stop_is_one_stopped_notice_never_plan_ready(db):  # noqa: F811
    _succeed(db, "s3-stop-0001", _QUOTA_STOP)
    assert _rows(db, "s3-stop-0001") == [
        ("plan_generation_failed", "high", "job:s3-stop-0001", "plan_generation_failed")]


def test_a_recovered_or_repeated_notice_is_never_a_second_row(db):  # noqa: F811
    _succeed(db, "s3-rep-0001", _ESCALATED)
    for _ in range(2):
        assert gn.queue_completion_notices(db, job_id="s3-rep-0001", doctor_id=_DID, patient_id=4242,
                                           result=_ESCALATED, outcome="draft_incomplete")
        db.commit()
    assert len(_rows(db, "s3-rep-0001")) == 1


def test_a_stronger_statement_upgrades_the_one_row_in_place(db):  # noqa: F811
    _succeed(db, "s3-up-0001", {})
    [(kind, priority, key, _)] = _rows(db, "s3-up-0001")
    assert (kind, priority) == ("plan_pending_approval", "high")
    before = db.query(Notification.id).filter(Notification.dedup_key == key).scalar()
    assert gn.queue_completion_notices(db, job_id="s3-up-0001", doctor_id=_DID, patient_id=4242,
                                       result=_ESCALATED, outcome="draft_incomplete")
    db.commit()
    assert _rows(db, "s3-up-0001") == [
        ("plan_requires_review", "critical", "job:s3-up-0001", "plan_requires_review")]
    row = db.query(Notification).filter(Notification.dedup_key == key).one()
    assert row.id == before and row.escalation_deadline_at is not None
    # A weaker statement never downgrades it.
    assert gn.queue_completion_notices(db, job_id="s3-up-0001", doctor_id=_DID, patient_id=4242,
                                       result={}, outcome="completed_four_language")
    db.commit()
    assert _rows(db, "s3-up-0001")[0][:2] == ("plan_requires_review", "critical")
