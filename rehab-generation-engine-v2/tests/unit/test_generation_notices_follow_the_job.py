"""DC-6, E1-7, DC-7: the doctor's generation notices follow what happens to the job.

Real SqlJobRepo transitions and the real notification router on the SQLite test database.

DC-6  A failed generation notified nobody, even after paid calls (3/3 live): only mark_succeeded
      staged a notice and ROUTING_RULES had no failure event.
E1-7  `plan_requires_review` carries a 120-minute acknowledgement deadline, and only the inbox's
      acknowledge/resolve endpoints set `acknowledged_at`. A doctor who approved or rejected the
      plan on the plan screen left it open and the escalation sweeper paged a clinic administrator
      (live 2026-10-04: notice 759 -> 767).
DC-7  The per-event inbox row of a tier-2 event was written `status="queued"` with the model
      default `delivery_state="queued"` and no `eligible_at`: the push claimer never selects it and
      the coalesce flush never moves it (20/20 live plan_pending_approval rows).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.notification import (
    Notification,
    NotificationCoalesceQueue,
    NotificationDedupKey,
    NotificationDigestQueue,
    NotificationPreference,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.services.generation_notifications import queue_completion_notices
from app.services.notification_push_delivery import due_push_filter
from app.services.notification_templates import render
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

_DID = 77031
_CID = 7
_PID = 4242


@pytest.fixture
def db():
    tables = [PlanGenerationJob, PlanGenerationEvent, Notification, NotificationPreference,
              NotificationCoalesceQueue, NotificationDigestQueue, NotificationDedupKey]
    create_tables(engine, [t.__table__ for t in tables])
    s = SessionLocal()
    # The doctor, patient (and its clinic) and the plan an approval names, as the migrated FKs require.
    seed(s, users=[_DID], patients=[(_PID, _CID)], plans=[(1, _PID, _CID)])
    s.commit()

    def purge():
        s.rollback()
        s.query(Notification).filter(Notification.user_id == _DID).delete()
        s.query(NotificationCoalesceQueue).filter(NotificationCoalesceQueue.user_id == _DID).delete()
        s.query(NotificationDedupKey).filter(NotificationDedupKey.user_id == _DID).delete()
        ids = [r[0] for r in s.query(PlanGenerationJob.id).filter(PlanGenerationJob.doctor_id == _DID)]
        if ids:
            s.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id.in_(ids)).delete(
                synchronize_session=False
            )
        s.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        s.commit()

    purge()
    try:
        yield s
    finally:
        purge()
        s.close()


def _seed(db, job_id: str, status: str, **kw) -> str:
    db.add(PlanGenerationJob(
        id=job_id, doctor_id=_DID, clinic_id=_CID, patient_id=_PID, status=status,
        progress_step=status, request_payload={"patient_id": _PID, "output_language": "ru"},
        request_hash=f"h-{job_id}", created_at=datetime.now(timezone.utc), **kw,
    ))
    db.commit()
    return job_id


def _notices(db, kind: str) -> list[Notification]:
    db.expire_all()
    return db.query(Notification).filter(Notification.user_id == _DID,
                                         Notification.notification_type == kind).all()


def test_dc6_a_failed_generation_tells_the_doctor(db):
    job = _seed(db, "dc6-job-0001", "running", worker_id=get_worker_id(), attempt_count=1)
    assert asyncio.run(SqlJobRepo(db).mark_failed(job_id=job, code="PROVIDER_TIMEOUT", message="m"))
    rows = _notices(db, "plan_generation_failed")
    assert len(rows) == 1, "a failed generation notified nobody"
    assert rows[0].deep_link == f"/plans/jobs/{job}"
    for lang in ("en", "ru", "uz", "uz-cyrl"):
        title, body = render(rows[0].template_key, lang, rows[0].template_params)
        assert title and body and "{" not in title + body, lang


def test_dc6_a_job_failed_before_any_claim_tells_the_doctor(db):
    job = _seed(db, "dc6-job-0002", "queued")
    assert asyncio.run(SqlJobRepo(db).fail_unclaimed(job_id=job, code="ADMISSION_REFUSED", message="m"))
    assert len(_notices(db, "plan_generation_failed")) == 1


def _review_notice(db, job: str) -> Notification:
    result = {"__meta": {"escalation_level": "escalated",
                         "escalation_reasons": [{"code": "acute_activation_review", "count": 1}]}}
    queue_completion_notices(db, job_id=job, doctor_id=_DID, patient_id=_PID, result=result,
                             outcome="completed_four_language")
    db.commit()
    [notice] = _notices(db, "plan_requires_review")
    assert notice.escalation_deadline_at is not None and notice.acknowledged_at is None
    return notice


def _sweeper_would_page(db) -> list[int]:
    """The host sweeper's selection (notification_jobs.py:2183-2192) a clock 3 h ahead."""
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    db.expire_all()
    return [n.id for n in db.query(Notification).filter(
        Notification.user_id == _DID,
        Notification.escalation_deadline_at.isnot(None),
        Notification.escalation_deadline_at <= later,
        Notification.acknowledged_at.is_(None),
        Notification.is_resolved.is_(False),
    )]


def test_e17_rejecting_the_plan_closes_its_review_notice(db):
    job = _seed(db, "e17-job-0001", "succeeded")
    _review_notice(db, job)
    asyncio.run(SqlJobRepo(db).mark_rejected(job_id=job, doctor_id=_DID, clinic_id=_CID, rejection_reason=None))
    assert _sweeper_would_page(db) == [], "a handled plan still pages an administrator"
    [notice] = _notices(db, "plan_requires_review")
    assert notice.acknowledged_by == _DID and notice.is_resolved is True


def test_e17_approving_the_plan_closes_its_review_notice(db):
    from app.features.plan_generation.infrastructure.job_repo import apply_approval

    job = _seed(db, "e17-job-0002", "approving")
    _review_notice(db, job)
    assert apply_approval(db, job_id=job, doctor_id=_DID, clinic_id=_CID, plan_id=1) == 1
    assert _sweeper_would_page(db) == []


def test_e17_another_jobs_notice_stays_open(db):
    job = _seed(db, "e17-job-0003", "succeeded")
    other = _seed(db, "e17-job-0004", "succeeded")
    _review_notice(db, other)
    asyncio.run(SqlJobRepo(db).mark_rejected(job_id=job, doctor_id=_DID, clinic_id=_CID, rejection_reason=None))
    assert len(_sweeper_would_page(db)) == 1


def test_dc7_a_tier2_inbox_row_is_not_an_undelivered_push(db):
    job = _seed(db, "dc7-job-0001", "succeeded")
    queue_completion_notices(db, job_id=job, doctor_id=_DID, patient_id=_PID, result={},
                             outcome="completed_four_language")
    db.commit()
    [row] = _notices(db, "plan_pending_approval")
    assert (row.status, row.delivery_state) == ("pending", "skipped")
    assert row.delivery_error == "coalesced"
    db.expire_all()
    due = db.query(Notification.id).filter(Notification.user_id == _DID,
                                           Notification.delivery_state == "queued").all()
    assert due == [], "an inbox row left looking like a queued push"
    assert db.query(NotificationCoalesceQueue).filter(NotificationCoalesceQueue.user_id == _DID).count() == 1
    assert due_push_filter is not None
