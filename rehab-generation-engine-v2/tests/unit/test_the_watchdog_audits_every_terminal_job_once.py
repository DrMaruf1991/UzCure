"""THE WATCHDOG RUNS ON PERSISTED RECORDS AND LEAVES ONE DURABLE RECORD (directive
2026-10-16 §3): a terminal job - succeeded, failed, held - is audited from its own
rows, the verdict is ONE `watchdog_audit` event plus the `__meta.watchdog` summary
the approval gate reads; a second audit is a read, not a second event; a job that is
not terminal is not audited; a missed audit is found by the bounded reconciliation;
an injected invented exercise id is a BLOCK that refuses approval end to end.
Nothing here calls a provider.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application.approval_readiness import approval_blockers
from app.features.plan_generation.application.watchdog import EVENT_TYPE
from app.features.plan_generation.infrastructure import watchdog_audit as wa
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.features.plan_generation.api import review_route_harness as harness
from tests.fixture_schema import create_tables

_DID, _CID = 90311, 7
REGISTRY = {"OSTEO_VERT_SPARE_001", "SIT_TO_STAND_002", "KNEE_EXT_001"}


@pytest.fixture
def db(monkeypatch):
    create_tables(engine, [PlanGenerationJob.__table__, PlanGenerationEvent.__table__, PlanGenerationCall.__table__])
    s = SessionLocal()
    seed(s, users=[_DID], patients=[(4311, _CID)])
    s.commit()
    monkeypatch.setattr(wa, "_registry_ids", lambda _db: set(REGISTRY))

    def _purge():
        s.rollback()
        ids = [r[0] for r in s.query(PlanGenerationJob.id).filter(PlanGenerationJob.doctor_id == _DID).all()]
        if ids:
            s.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id.in_(ids)).delete(synchronize_session=False)
            s.query(PlanGenerationCall).filter(PlanGenerationCall.job_id.in_(ids)).delete(synchronize_session=False)
        s.query(PlanGenerationJob).filter(PlanGenerationJob.doctor_id == _DID).delete()
        s.commit()

    _purge()
    try:
        yield s
        _purge()
    finally:
        s.close()


def _seed(db, job_id, *, status="succeeded", result="default", completed=True, **kw):
    now = datetime.now(timezone.utc)
    row = PlanGenerationJob(
        id=job_id, doctor_id=_DID, clinic_id=_CID, status=status, progress_step=kw.pop("progress_step", status),
        request_payload={"patient_id": 4311, "output_language": "en"}, request_hash=f"wd-{job_id}",
        created_at=now - timedelta(seconds=200), completed_at=(now if completed else None),
        result_json=(deepcopy(harness.plan()) if result == "default" else result), attempt_count=1, **kw,
    )
    db.add(row)
    db.commit()
    return job_id


def _events(db, job_id):
    return db.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id == job_id, PlanGenerationEvent.event_type == EVENT_TYPE).all()


def test_a_succeeded_job_gets_one_event_and_the_summary_the_gate_reads(db):
    _seed(db, "wd-ok")
    report = wa.audit_job(db, "wd-ok")
    assert report is not None and report["contract_version"] == "watchdog/1.0.0" and report["source"] == "worker"
    events = _events(db, "wd-ok")
    assert len(events) == 1 and events[0].meta["release"] == report["release"]
    db.expire_all()
    row = db.get(PlanGenerationJob, "wd-ok")
    assert row.result_json["__meta"]["watchdog"]["release"] == report["release"]
    assert row.result_json["__meta"]["watchdog"]["issue_keys"] == report["issue_keys"]
    # the second call is a read: no second event
    again = wa.audit_job(db, "wd-ok")
    assert again["audited_at"] == report["audited_at"] and len(_events(db, "wd-ok")) == 1
    # force re-audits and keeps the newest verdict as the one served
    forced = wa.audit_job(db, "wd-ok", force=True, source="reconcile")
    assert forced["source"] == "reconcile" and len(_events(db, "wd-ok")) == 2
    assert wa.latest_audit(db.query(PlanGenerationEvent).filter(PlanGenerationEvent.job_id == "wd-ok").order_by(PlanGenerationEvent.id).all())["source"] == "reconcile"


def test_an_invented_exercise_id_blocks_approval_end_to_end(db):
    body = deepcopy(harness.plan())
    exercise = body["phases"][0]["exercises"][0]
    exercise["exercise_id"] = "INVENTED_999"
    exercise["origin"] = "registry"
    exercise["registry_provenance"] = {"registry_id": "INVENTED_999", "registry_version": 1, "registry_content_sha256": "0" * 64}
    _seed(db, "wd-invented", result=body)
    report = wa.audit_job(db, "wd-invented")
    assert report["release"] == "BLOCK" and any(v["check"] == "W-01" and v["severity"] == "BLOCK" for v in report["verdicts"])
    db.expire_all()
    stored = db.get(PlanGenerationJob, "wd-invented").result_json
    assert stored["__meta"]["watchdog"]["checks"] == ["W-01"] or "W-01" in stored["__meta"]["watchdog"]["checks"]
    blockers = approval_blockers(status="succeeded", result=stored, episode_status="open", current_revision=0, expected_edit_count=0)
    assert any(b.reason == "WATCHDOG_BLOCK" and "W-01" in b.details["codes"] for b in blockers), [b.reason for b in blockers]


def test_a_failed_job_without_a_result_is_audited_too(db):
    _seed(db, "wd-failed", status="failed", result=None, error_code="JOB_TIMEOUT")
    report = wa.audit_job(db, "wd-failed")
    assert report is not None and len(_events(db, "wd-failed")) == 1
    assert report["status"] == "failed"


def test_a_running_job_is_not_audited(db):
    _seed(db, "wd-running", status="running", completed=False)
    assert wa.audit_job(db, "wd-running") is None and _events(db, "wd-running") == []


def test_the_event_and_summary_hold_no_clinical_text(db):
    _seed(db, "wd-text")
    report = wa.audit_job(db, "wd-text")
    import json

    blob = json.dumps(report).lower()
    body = harness.plan()
    for text in (body["phases"][0]["goal"], body["plan_metadata"]["diagnosis_short"]):
        assert str(text).lower() not in blob, text


def test_reconciliation_finds_the_job_the_worker_missed_and_no_other(db):
    _seed(db, "wd-missed")
    _seed(db, "wd-done")
    wa.audit_job(db, "wd-done")
    pending = wa.unaudited_terminal_jobs(db, since=datetime.now(timezone.utc) - timedelta(hours=1), limit=10)
    assert "wd-missed" in pending and "wd-done" not in pending
    audited = wa.reconcile(db, since=datetime.now(timezone.utc) - timedelta(hours=1), limit=10)
    assert "wd-missed" in audited and len(_events(db, "wd-missed")) == 1
    assert wa.reconcile(db, since=datetime.now(timezone.utc) - timedelta(hours=1), limit=10) == []


def test_the_summary_write_is_fenced_on_the_graded_revision(db, monkeypatch):
    """A doctor edit between the audit's read and its write keeps the edited row; the event alone stands."""
    _seed(db, "wd-fenced")
    original_inputs = wa.audit_inputs

    def inputs_then_edit(session, row):
        out = original_inputs(session, row)
        session.query(PlanGenerationJob).filter(PlanGenerationJob.id == "wd-fenced").update({"edit_count": 1}, synchronize_session=False)
        session.commit()
        return out

    monkeypatch.setattr(wa, "audit_inputs", inputs_then_edit)
    report = wa.audit_job(db, "wd-fenced")
    assert report is not None and len(_events(db, "wd-fenced")) == 1
    db.expire_all()
    assert "watchdog" not in (db.get(PlanGenerationJob, "wd-fenced").result_json.get("__meta") or {})


def test_a_displaced_worker_audits_nothing_but_the_owner_does(db):
    """A-DUR-10: the hook runs in the worker that wrote the terminal state; a worker that
    lost the job (another worker_id on the row) writes no event and no summary."""
    from app.features.plan_generation.jobs.identity import get_worker_id

    _seed(db, "wd-displaced", worker_id="other-host:1:deadbeef")
    assert wa.audit_job(db, "wd-displaced", require_claim=True) is None
    assert _events(db, "wd-displaced") == []
    db.expire_all()
    assert "watchdog" not in (db.get(PlanGenerationJob, "wd-displaced").result_json.get("__meta") or {})
    _seed(db, "wd-owner", worker_id=get_worker_id())
    assert wa.audit_job(db, "wd-owner", require_claim=True) is not None and len(_events(db, "wd-owner")) == 1


def test_reconciliation_never_commits_what_the_callers_session_staged(db):
    """A-DUR-10 in the full gate: the sweep stages rows it does not commit (the usage replay);
    the reconcile audits other jobs and must not persist that staged work with its own commit."""
    from app.models.plan_generation_call import PlanGenerationCall

    _seed(db, "wd-unaudited")  # a job the reconcile will audit (and commit)
    staged = PlanGenerationCall(job_id="wd-unaudited", stage="assess_patient_context", outcome="completed", call_index=0, attempt_no=1)
    db.add(staged)  # staged on the caller's session, never committed by the caller
    audited = wa.reconcile(since=datetime.now(timezone.utc) - timedelta(hours=1), limit=10)
    assert "wd-unaudited" in audited
    db.rollback()  # the caller discards its staged work, as the sweep does by closing
    assert db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == "wd-unaudited").count() == 0, "the reconcile's commit persisted the caller's staged row"
    assert len(_events(db, "wd-unaudited")) == 1
