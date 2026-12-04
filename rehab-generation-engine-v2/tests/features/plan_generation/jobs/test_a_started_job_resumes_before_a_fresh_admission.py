"""A job that already started is offered a free slot before a fresh admission.

Directive Q2: "Preserve enough capacity for jobs already approaching verification
and completion." A queued job with ``attempt_count > 0`` was already claimed: its
completed stages are paid checkpoints and its immutable submission deadline
(v1188) has been running since admission. It is back in the queue only because
an interruption (an AI-service wait, a lost lease, a restart) put it there.

The poll ranked every queued row by its clinic's fleet-wide running count plus
its place in that clinic's queue. A fresh request from a clinic with nothing
running therefore took the next free slot ahead of a resumed job from a clinic
with one running elsewhere - although only the resumed job's deadline was
already consumed. Held behind a whole fresh generation, the resumed job reaches
its last useful resume and becomes a JOB_LIMIT draft: paid Assess/Author work
delivered unverified. Fairness between clinics still applies to FRESH work and
the dispatcher's per-clinic share still applies to every non-draft row.

Real ``worker._queued_jobs`` over the real job table (SQLite, same SQL).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.jobs import worker
from app.models.plan_generation_job import PlanGenerationJob


def _seed(factory, job_id, *, clinic, status="queued", attempts=0, created_ago, seconds_left,
          worker_id=None):
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(PlanGenerationJob(
            id=job_id, doctor_id=7, clinic_id=clinic, request_payload={},
            request_hash=f"hash-{job_id}", status=status, attempt_count=attempts,
            worker_id=worker_id, created_at=now - timedelta(seconds=created_ago),
            generation_deadline_at=now + timedelta(seconds=seconds_left)))
        db.commit()


def _ids(polled):
    return [row[0] for row in polled]


def test_a_resumed_job_is_offered_before_another_clinics_fresh_request(factory, monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", factory)
    # Clinic 11: one generation running on another process, one resumed after a wait.
    _seed(factory, "a-running", clinic=11, status="running", attempts=1, created_ago=30,
          seconds_left=210, worker_id="other-process")
    _seed(factory, "a-resumed", clinic=11, attempts=1, created_ago=120, seconds_left=120)
    # Clinic 12: nothing running, one fresh request admitted later.
    _seed(factory, "b-fresh", clinic=12, attempts=0, created_ago=1, seconds_left=239)

    polled = worker._queued_jobs()

    assert _ids(polled) == ["a-resumed", "b-fresh"]
    assert [getattr(row, "draft_only", False) for row in polled] == [False, False]


def test_started_jobs_are_ordered_by_the_deadline_they_are_spending(factory, monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", factory)
    _seed(factory, "late-deadline", clinic=11, attempts=1, created_ago=60, seconds_left=180)
    _seed(factory, "early-deadline", clinic=12, attempts=2, created_ago=150, seconds_left=90)

    assert _ids(worker._queued_jobs()) == ["early-deadline", "late-deadline"]


def test_fresh_requests_keep_their_round_robin_across_clinics(factory, monkeypatch):
    # The fairness this ordering must not lose (P2-T3): each clinic's oldest
    # fresh job first, the clinic with nothing running ahead of a busy one.
    monkeypatch.setattr(worker, "SessionLocal", factory)
    _seed(factory, "a-running", clinic=11, status="running", attempts=1, created_ago=30,
          seconds_left=210, worker_id="other-process")
    _seed(factory, "a-fresh-1", clinic=11, created_ago=20, seconds_left=220)
    _seed(factory, "a-fresh-2", clinic=11, created_ago=19, seconds_left=221)
    _seed(factory, "b-fresh-1", clinic=12, created_ago=2, seconds_left=238)

    assert _ids(worker._queued_jobs()) == ["b-fresh-1", "a-fresh-1", "a-fresh-2"]


def test_a_draft_only_job_still_goes_before_a_resumed_one(factory, monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", factory)
    _seed(factory, "resumed", clinic=11, attempts=1, created_ago=100, seconds_left=140)
    _seed(factory, "draft-only", clinic=12, attempts=1, created_ago=230, seconds_left=10)

    polled = worker._queued_jobs()

    assert _ids(polled) == ["draft-only", "resumed"]
    assert [getattr(row, "draft_only", False) for row in polled] == [True, False]


# ── the same poll on PostgreSQL (the SQL the dispatcher really runs) ──────────


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database")
def test_on_postgresql_a_resumed_job_takes_the_slot_before_a_quiet_clinics_fresh_request():
    from app.db.database import SessionLocal
    from app.models.clinic import Clinic
    from app.models.user import User

    db = SessionLocal()
    try:
        ids = {}
        clinics = {}
        for key in ("busy", "quiet"):
            clinic = Clinic(name=f"Resume order {key} {uuid.uuid4().hex[:6]}",
                            slug=f"resume-order-{key}-{uuid.uuid4().hex[:6]}")
            db.add(clinic)
            db.flush()
            doctor = User(role="doctor")
            db.add(doctor)
            db.flush()
            clinics[key] = (clinic.id, doctor.id)
        now = datetime.now(timezone.utc)

        def enqueue(key, name, *, status, attempts, deadline_in):
            clinic_id, doctor_id = clinics[key]
            job = PlanGenerationJob(
                id=uuid.uuid4().hex, doctor_id=doctor_id, clinic_id=clinic_id, status=status,
                request_payload={"note": name}, request_hash=uuid.uuid4().hex,
                attempt_count=attempts, generation_deadline_at=now + timedelta(seconds=deadline_in),
                worker_id="another-process" if status == "running" else None)
            db.add(job)
            db.commit()  # one transaction per enqueue: created_at is transaction time
            ids[name] = job.id

        enqueue("busy", "busy-running", status="running", attempts=1, deadline_in=200)
        enqueue("busy", "busy-resumed", status="queued", attempts=1, deadline_in=120)
        enqueue("quiet", "quiet-fresh", status="queued", attempts=0, deadline_in=239)
    finally:
        db.close()

    from app.features.plan_generation.jobs import worker

    mine = {ids["busy-resumed"], ids["quiet-fresh"]}
    order = [row[0] for row in worker._queued_jobs() if row[0] in mine]
    assert order == [ids["busy-resumed"], ids["quiet-fresh"]]
