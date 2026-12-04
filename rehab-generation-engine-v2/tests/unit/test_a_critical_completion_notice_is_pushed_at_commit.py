"""E2-7: the tier-1 completion notice is pushed when the plan commits, not at the next sweep.

`plan_requires_review` is a tier-1 (critical) notice: push, 120-minute acknowledgement deadline.
mark_succeeded staged it in the fenced result transaction with the push prepared
(`delivery_state="queued"`, `eligible_at=now`) and then nothing sent it: the identities the router
returned (`_push_notifications`) were dropped by queue_completion_notices, and the worker's own
comment read "Queued pushes recover independently". The only sender was the host's 5-minute
`push_retry_sweeper_job` (notification_jobs.py:2089, background_scheduler.py:1133), so a critical
notice waited up to five minutes for a doctor who was waiting for the plan.

Now the identities staged in the winning commit are delivered right after it, through the same
claim/send/record path the sweeper uses (claimed FOR UPDATE SKIP LOCKED, so the sweeper and this
delivery never both send it). A delivery error never touches the committed plan; the row stays
for the sweeper.

Real SqlJobRepo and the real router on the SQLite test database; the provider send is recorded.
"""
from __future__ import annotations

import asyncio

import pytest

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.notification import Notification, NotificationPreference
from app.models.plan_generation_job import PlanGenerationJob
from app.services import notification_push_delivery
from tests.unit.test_generation_notices_follow_the_job import _DID, _seed, db  # noqa: F401

_ESCALATED = {
    "__meta": {
        "escalation_level": "escalated",
        "escalation_reasons": [{"code": "acute_activation_review", "count": 1}],
    }
}


@pytest.fixture
def device(db):  # noqa: F811
    db.query(NotificationPreference).filter(NotificationPreference.user_id == _DID).delete()
    db.add(NotificationPreference(user_id=_DID, push_token="device-token", push_platform="fcm"))
    db.commit()
    yield
    db.query(NotificationPreference).filter(NotificationPreference.user_id == _DID).delete()
    db.commit()


@pytest.fixture
def sent(monkeypatch):
    calls: list[dict] = []

    async def deliver(bind, identities):
        # What the claim would see: the row must already be committed.
        with SessionLocal() as fresh:
            committed = {
                row.id: (row.notification_type, row.delivery_state)
                for row in fresh.query(Notification).filter(
                    Notification.id.in_([i for i, _ in identities])
                )
            }
            status = {
                j.id: j.status for j in fresh.query(PlanGenerationJob.id, PlanGenerationJob.status)
            }
        calls.append({"identities": list(identities), "committed": committed, "jobs": status})
        return {"channels_succeeded": ["push"] * len(identities), "errors": []}

    monkeypatch.setattr(notification_push_delivery, "deliver_prepared_pushes", deliver)
    return calls


def test_the_review_notice_is_pushed_right_after_the_plan_commits(db, device, sent):  # noqa: F811
    job = _seed(db, "e27-job-0001", "running", worker_id=get_worker_id(), attempt_count=1)

    assert asyncio.run(SqlJobRepo(db).mark_succeeded(job_id=job, result=_ESCALATED))

    db.expire_all()
    [review] = db.query(Notification).filter(
        Notification.user_id == _DID, Notification.notification_type == "plan_requires_review"
    ).all()
    assert sent, "the critical notice waited for the 5-minute sweeper"
    assert [(review.id, _DID)] == sent[0]["identities"]
    assert sent[0]["committed"][review.id] == ("plan_requires_review", "queued")
    assert sent[0]["jobs"][job] == "succeeded", "delivery happens only after the result commit"


def test_a_fenced_out_worker_pushes_nothing(db, device, sent):  # noqa: F811
    job = _seed(db, "e27-job-0002", "running", worker_id="another-worker", attempt_count=1)

    assert not asyncio.run(SqlJobRepo(db).mark_succeeded(job_id=job, result=_ESCALATED))
    assert sent == []


def test_a_delivery_error_leaves_the_plan_and_the_row_for_the_sweeper(
    db, device, monkeypatch  # noqa: F811
):
    async def broken(bind, identities):
        raise RuntimeError("provider unreachable")

    monkeypatch.setattr(notification_push_delivery, "deliver_prepared_pushes", broken)
    job = _seed(db, "e27-job-0003", "running", worker_id=get_worker_id(), attempt_count=1)

    assert asyncio.run(SqlJobRepo(db).mark_succeeded(job_id=job, result=_ESCALATED))
    db.expire_all()
    assert db.get(PlanGenerationJob, job).status == "succeeded"
    [review] = db.query(Notification).filter(
        Notification.user_id == _DID, Notification.notification_type == "plan_requires_review"
    ).all()
    assert review.delivery_state == "queued" and review.eligible_at is not None
