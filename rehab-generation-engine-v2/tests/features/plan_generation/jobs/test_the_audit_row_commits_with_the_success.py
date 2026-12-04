"""A generated plan's signed audit row exists exactly when its job's success committed.

THE DEFECT (workstream U4, reproduced on ISOLATED-PG by
tests/gates/test_stage_fault_gate.py::test_u4_a_success_write_past_the_deadline_leaves_no_phantom_audit_row):
the worker committed the evidence-ledger row on its own, then made the fenced
success write. Every way that write could fail to commit - the finalization overran
the job's deadline (mark_succeeded expires the job instead), the claim was
displaced, the process died, the database stayed away - left a signed
"plan generated, doctor review required" row of a plan no job holds. The doctor's
pending reviews (doctor_signoff_service.get_pending_reviews) list it for good, and
a recovered attempt signed a second row for the same job.

THE INVARIANT: the row is inserted inside the success transaction, after the fenced
UPDATE matched, and is rolled back with it. These tests drive the real
SqlJobRepo.mark_succeeded on SQLite with a stand-in row of the same shape of
lifecycle (the real evidence_ledger has PostgreSQL ARRAY columns; the gate test
uses it).
"""

from __future__ import annotations

import inspect
from datetime import timedelta

import pytest
from sqlalchemy import Column, String
from sqlalchemy.orm import declarative_base

from app.features.plan_generation.domain.errors import LedgerWriteError
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.jobs.test_submission_deadline import seed

_Base = declarative_base()


class _AuditRow(_Base):
    __tablename__ = "audit_row_probe"
    plan_id = Column(String(36), primary_key=True)


@pytest.fixture
def audit(factory):
    with factory() as db:
        _Base.metadata.create_all(db.get_bind())
    return factory


def _rows(factory) -> list[str]:
    with factory() as db:
        return [row.plan_id for row in db.query(_AuditRow).all()]


def _job(factory):
    with factory() as db:
        return db.get(PlanGenerationJob, "deadline-job")


async def test_a_committed_success_carries_its_audit_row_once(audit, now_utc):
    seed(audit, now_utc, status="running", expired=False)
    with audit() as db:
        won = await SqlJobRepo(db).mark_succeeded(
            job_id="deadline-job",
            worker_id="owner",
            result={"x": 1},
            evidence_ledger=_AuditRow(plan_id="a1"),
        )
    assert won is True
    assert _job(audit).status == "succeeded"
    assert _rows(audit) == ["a1"]


async def test_a_success_expired_during_finalization_leaves_no_audit_row(
    audit, monkeypatch, now_utc
):
    """Exactly the gate's reproduction, offline: the clock passes the deadline
    while the success transaction is being built."""
    from app.features.plan_generation.infrastructure import job_deadline
    from app.services import generation_notifications

    seed(audit, now_utc, status="running", expired=False)
    clock = [now_utc]

    class Clock:
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(job_deadline, "datetime", Clock)

    def finalization(*a, **k):
        clock[0] += timedelta(seconds=300)

    monkeypatch.setattr(generation_notifications, "queue_completion_notices", finalization)
    with audit() as db:
        won = await SqlJobRepo(db).mark_succeeded(
            job_id="deadline-job",
            worker_id="owner",
            result={"x": 1},
            evidence_ledger=_AuditRow(plan_id="a2"),
        )
    row = _job(audit)
    assert won is False
    assert (row.status, row.error_code) == ("failed", "GENERATION_DEADLINE_EXPIRED")
    assert _rows(audit) == [], "a success that did not commit left its audit row"


async def test_a_displaced_claims_success_leaves_no_audit_row(audit, now_utc):
    seed(audit, now_utc, status="running", expired=False)
    with audit() as db:
        won = await SqlJobRepo(db).mark_succeeded(
            job_id="deadline-job",
            worker_id="someone-else",
            result={"x": 1},
            evidence_ledger=_AuditRow(plan_id="a3"),
        )
    assert won is False
    assert _job(audit).status == "running"
    assert _rows(audit) == []


async def test_an_audit_row_the_database_refuses_fails_closed_and_publishes_nothing(audit, now_utc):
    """Not an outage: the row cannot be written (here: its key exists). The plan is
    never offered without its row - LedgerWriteError, the job not succeeded."""
    seed(audit, now_utc, status="running", expired=False)
    with audit() as db:
        db.add(_AuditRow(plan_id="taken"))
        db.commit()
    with audit() as db:
        with pytest.raises(LedgerWriteError):
            await SqlJobRepo(db).mark_succeeded(
                job_id="deadline-job",
                worker_id="owner",
                result={"x": 1},
                evidence_ledger=_AuditRow(plan_id="taken"),
            )
    row = _job(audit)
    assert row.status == "running" and row.result_json is None
    assert _rows(audit) == ["taken"]


def test_the_worker_never_commits_an_audit_row_outside_the_success_write():
    """The generating worker builds the row and hands it to mark_succeeded; the
    stand-alone committing writer is not on its path."""
    from app.features.plan_generation.jobs import worker

    source = inspect.getsource(worker)
    assert "write_ledger_entry" not in source
    assert "evidence_ledger=ledger_entry" in inspect.getsource(worker._run_job_inner)
