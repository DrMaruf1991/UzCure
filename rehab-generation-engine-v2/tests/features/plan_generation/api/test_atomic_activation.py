"""Real Postgres approval + activation transaction; no generation/provider calls."""

from __future__ import annotations

import asyncio
import copy
import json
import os

import pytest
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.features.plan_generation.api.current_plan_fixture import master_revision
from tests.features.plan_generation.api.current_plan_fixture import review_fields

from tests._reference_rows import seed
from sqlalchemy import text

from tests.features.plan_generation.api.test_approval import (
    _disable_rate_limit, _seed_fk_targets, _seed_current_job,
    client, db_session,
)
from app.features.plan_generation.application.activate_use_case import ApproveActivatePlanUseCase
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
from app.features.plan_generation.infrastructure.activation_transaction import SqlActivationTransaction
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.models.plan_generation_job import PlanGenerationJob

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"), reason="Requires dedicated Postgres",
)]


def _body(**changes):
    return {"expected_patient_id": 1, "expected_edit_count": 0, **changes}


def _url(job_id):
    return f"/api/plans/jobs/{job_id}/approve-activate"


def _job_with_findings(db):
    job_id = _seed_current_job(db)
    job = db.get(PlanGenerationJob, job_id)
    result = copy.deepcopy(job.result_json)
    result["safety_alerts"] = [
        {"alert": "Recorded near-fall", "detail": "Supervised standing is specified."},
        {"alert": "Recorded activity restriction", "detail": "The current restriction must be reviewed."},
    ]
    job.result_json = current_presentations(result)
    db.commit()
    return job_id


def _finding_answers(client, job_id):
    saved = client.get(f"/api/plans/jobs/{job_id}")
    assert saved.status_code == 200, saved.text
    return [{"finding_id": row["finding_id"], "disposition": "acknowledged", "note": "Recorded review decision"}
            for row in saved.json()["result"]["safety_alerts"]]


def test_a_safety_alert_left_undecided_is_approved_with_the_plan(client, db_session):
    """Minimum safety layer (owner, 2026-10-07): the plan's safety alerts are
    its content; approving the plan confirms them, and a decision given on one
    is recorded with its words. A missing decision on a finding that needs one
    stays refused (contract scenario blocker_finding_disposition_missing)."""
    job_id = _job_with_findings(db_session)
    answers = _finding_answers(client, job_id)[:1]
    reply = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(finding_dispositions=answers)})
    assert reply.status_code == 201, reply.text
    record = db_session.get(PlanGenerationJob, job_id).result_json["__meta"]["finding_dispositions"]
    assert [row["finding_id"] for row in record] == [answers[0]["finding_id"]]


@pytest.mark.parametrize("decision", ["stopped", "duplicate", "unknown"])
def test_atomic_findings_require_one_explicit_current_nonstop_decision(client, db_session, decision):
    job_id = _job_with_findings(db_session)
    answers = _finding_answers(client, job_id)
    if decision == "stopped":
        answers[0]["disposition"] = "stopped"
    elif decision == "duplicate":
        # A later acknowledgement cannot overwrite an earlier explicit Stop.
        answers.insert(0, {**answers[0], "disposition": "stopped"})
    else:
        answers[0]["finding_id"] = "different-finding"
    reply = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(finding_dispositions=answers)})
    assert reply.status_code == 409, reply.text
    _assert_unwritten(db_session, job_id)
    assert "finding_dispositions" not in (db_session.get(PlanGenerationJob, job_id).result_json.get("__meta") or {})


def test_atomic_findings_persist_exact_words_and_bind_replay_to_the_decision(client, db_session):
    from app.models.rehab_plan import RehabPlan
    job_id = _job_with_findings(db_session)
    answers = _finding_answers(client, job_id)
    answers[1] = {**answers[1], "disposition": "amended", "note": "Recorded amendment reviewed"}
    first = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(finding_dispositions=answers)})
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert receipt["reviewed_edit_count"] == receipt["activated_edit_count"] == 0
    db_session.expire_all()
    job = db_session.get(PlanGenerationJob, job_id)
    record = job.result_json["__meta"]["finding_dispositions"]
    assert record[0]["alert"] == "Recorded near-fall"
    assert record[0]["detail"] == "Supervised standing is specified."
    assert [{k: row[k] for k in ("finding_id", "disposition", "note")} for row in record] == answers
    plan_record = db_session.get(RehabPlan, receipt["plan_id"]).ai_raw_response
    assert plan_record["__meta"]["finding_dispositions"] == record
    read = client.get(f"/api/plans/jobs/{job_id}")
    assert read.json()["edit_count"] == 0
    assert read.json()["result"]["__meta"]["finding_dispositions"] == record
    replay = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(finding_dispositions=list(reversed(answers)))})
    assert replay.status_code == 201 and replay.json() == {**receipt, "replayed": True}
    changed = [{**answers[0], "note": "A different decision note"}, answers[1]]
    assert client.post(_url(job_id), json={**review_fields(client, job_id), **_body(finding_dispositions=changed)}).status_code == 409


def test_atomic_findings_do_not_persist_when_activation_rolls_back(client, db_session, monkeypatch):
    job_id = _job_with_findings(db_session)
    answers = _finding_answers(client, job_id)
    def fail_after_tasks(self, **kwargs):
        assert self._db.execute(text("SELECT count(*) FROM daily_tasks")).scalar() > 0
        raise ValueError("Injected activation failure after finding decisions were written")
    monkeypatch.setattr(SqlPlanWriter, "_write_signoff_best_effort", fail_after_tasks)
    reply = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(finding_dispositions=answers)})
    assert reply.status_code == 409, reply.text
    _assert_unwritten(db_session, job_id)
    assert "finding_dispositions" not in (db_session.get(PlanGenerationJob, job_id).result_json.get("__meta") or {})


def _assert_unwritten(db, job_id):
    db.expire_all()
    job = db.get(PlanGenerationJob, job_id)
    assert job.status == "succeeded" and job.plan_id is None and job.approved_at is None
    assert job.edit_count == 0
    for table in ("rehab_plans", "rehab_phases", "plan_exercises", "daily_tasks",
                  "patient_medications", "plan_activation_receipts", "plan_generation_events"):
        assert db.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table


def test_success_is_active_and_exact_replay_survives_new_session(client, db_session):
    job_id = _seed_current_job(db_session)
    generated_at = db_session.get(PlanGenerationJob, job_id).completed_at
    assert client.get(f"/api/plans/jobs/{job_id}/activation").status_code == 404
    first = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["status"] == "delivered" and body["replayed"] is False
    assert body["reviewed_edit_count"] == body["activated_edit_count"] == 0 and body["version_number"] == 1.0
    row = db_session.execute(text("SELECT status, is_current_version, approved_at, delivered_at "
                                  "FROM rehab_plans WHERE id=:id"), {"id": body["plan_id"]}).first()
    assert row.status == "delivered" and row.is_current_version
    assert row.approved_at.isoformat() == body["approved_at"]
    assert row.delivered_at.isoformat() == body["delivered_at"]
    counts = {table: db_session.execute(text(f"SELECT count(*) FROM {table}")).scalar()
              for table in ("rehab_plans", "daily_tasks", "patient_medications", "plan_activation_receipts")}
    assert counts["rehab_plans"] == counts["plan_activation_receipts"] == 1
    assert counts["daily_tasks"] > 0
    # Each HTTP request has a fresh Session; no memory Idempotency-Key cache.
    again = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert again.status_code == 201, again.text
    assert again.json() == {**body, "replayed": True}
    recovered = client.get(f"/api/plans/jobs/{job_id}/activation")
    assert recovered.status_code == 200 and recovered.json() == {**body, "replayed": True}
    db_session.expire_all()
    assert db_session.get(PlanGenerationJob, job_id).completed_at == generated_at
    for table, count in counts.items():
        assert db_session.execute(text(f"SELECT count(*) FROM {table}")).scalar() == count
    assert db_session.execute(text("SELECT count(*) FROM patient_medications WHERE is_active")).scalar() == 0


def test_read_receipt_refuses_a_job_reassigned_to_another_clinic(client, db_session):
    job_id = _seed_current_job(db_session)
    assert client.post(_url(job_id), json={**review_fields(client, job_id), **_body()}).status_code == 201
    seed(db_session, clinics=[99])  # the other clinic exists (FK on the migrated schema)
    db_session.query(PlanGenerationJob).filter_by(id=job_id).update({"clinic_id": 99})
    db_session.commit()
    assert client.get(f"/api/plans/jobs/{job_id}/activation").status_code == 404


def test_late_activation_failure_rolls_back_approval_and_patient_task_writes(client, db_session, monkeypatch):
    job_id = _seed_current_job(db_session)
    def fail_after_tasks(self, **kwargs):
        assert self._db.execute(text("SELECT count(*) FROM daily_tasks")).scalar() > 0
        raise ValueError("Injected final activation failure")
    monkeypatch.setattr(SqlPlanWriter, "_write_signoff_best_effort", fail_after_tasks)
    result = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert result.status_code == 409, result.text
    _assert_unwritten(db_session, job_id)


def test_receipt_failure_rolls_back_both_approval_and_delivery(client, db_session, monkeypatch):
    job_id = _seed_current_job(db_session)
    reviewed_master = master_revision(db_session, job_id)
    async def fail_receipt(self, *args, **kwargs):
        from app.features.plan_generation.domain import JobNotApprovable
        raise JobNotApprovable("Injected durable receipt failure")
    monkeypatch.setattr(SqlActivationTransaction, "record", fail_receipt)
    result = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert result.status_code == 409, result.text
    _assert_unwritten(db_session, job_id)


@pytest.mark.parametrize("changes", [{"expected_patient_id": 999}, {"expected_edit_count": 3}])
def test_wrong_patient_or_stale_review_cannot_write(client, db_session, changes):
    job_id = _seed_current_job(db_session)
    result = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(**changes)})
    assert result.status_code == 409, result.text
    _assert_unwritten(db_session, job_id)


@pytest.mark.parametrize("field", ["expected_patient_id", "expected_edit_count"])
def test_exact_patient_and_revision_are_required(client, db_session, field):
    job_id = _seed_current_job(db_session)
    body = _body(); del body[field]
    assert client.post(_url(job_id), json={**review_fields(client, job_id), **body}).status_code == 422
    _assert_unwritten(db_session, job_id)


@pytest.mark.parametrize("field,value", [("doctor_id", 99), ("clinic_id", 99)])
def test_job_scope_is_enforced_before_receipt_replay(client, db_session, field, value):
    job_id = _seed_current_job(db_session)
    seed(db_session, clinics=[99], users=[99])  # the other scope exists (FKs on the migrated schema)
    db_session.query(PlanGenerationJob).filter_by(id=job_id).update({field: value})
    db_session.commit()
    result = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert result.status_code == 404, result.text
    _assert_unwritten(db_session, job_id)


def test_changed_decision_cannot_replay_success(client, db_session):
    job_id = _seed_current_job(db_session)
    assert client.post(_url(job_id), json={**review_fields(client, job_id), **_body()}).status_code == 201
    changed = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(note="A different decision")})
    assert changed.status_code == 409, changed.text
    assert db_session.execute(text("SELECT count(*) FROM rehab_plans")).scalar() == 1


def test_media_acceptance_preserves_reviewed_revision_and_durable_replay(client, db_session):
    job_id = _seed_current_job(db_session)
    job = db_session.get(PlanGenerationJob, job_id)
    result = copy.deepcopy(job.result_json)
    result["__meta"]["safety"] = {"media_bindings": [{
        "claim_path": "phases.0.exercises.0", "media_state": "DOCTOR_MAY_ADD",
    }]}
    result["phases"][0]["exercises"][0]["media_state"] = "unavailable"
    job.result_json = current_presentations(result); db_session.commit()
    body = _body(media_accepted_without_video=["phases.0.exercises.0"])
    first = client.post(_url(job_id), json={**review_fields(client, job_id), **body})
    assert first.status_code == 201, first.text
    db_session.expire_all()
    saved = db_session.get(PlanGenerationJob, job_id)
    assert saved.edit_count == 0
    # Doctor acceptance resolves delivery, not whether a useful video exists.
    binding = saved.result_json["__meta"]["safety"]["media_bindings"][0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["accepted_without_video"] is True
    assert saved.result_json["phases"][0]["exercises"][0]["media_state"] == "unavailable"
    second = client.post(_url(job_id), json={**review_fields(client, job_id), **body})
    assert second.status_code == 201 and second.json()["replayed"], second.text
    assert second.json()["reviewed_edit_count"] == 0
    assert second.json()["activated_edit_count"] == 0
    restored = client.get(f"/api/plans/jobs/{job_id}/activation")
    assert restored.status_code == 200, restored.text
    assert restored.json()["reviewed_edit_count"] == 0
    assert restored.json()["activated_edit_count"] == 0
    # A later database revision cannot masquerade as this exact activation.
    db_session.query(PlanGenerationJob).filter_by(id=job_id).update({"edit_count": 2})
    db_session.commit()
    assert client.get(f"/api/plans/jobs/{job_id}/activation").status_code == 409
    assert client.post(_url(job_id), json={**review_fields(client, job_id), **body}).status_code == 409


def test_existing_critical_ack_and_abstention_gates_remain(client, db_session):
    job_id = _seed_current_job(db_session)
    job = db_session.get(PlanGenerationJob, job_id)
    original = copy.deepcopy(job.result_json)
    job.result_json = current_presentations({**original, "verdict": "insufficient_information"}); db_session.commit()
    assert client.post(_url(job_id), json={**review_fields(client, job_id), **_body()}).status_code == 409
    _assert_unwritten(db_session, job_id)
    job.result_json = current_presentations({**original, "drug_interactions": [{"title": "Fixture warning", "severity": "Block"}]})
    db_session.commit()
    result = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert result.status_code == 409 and "CRITICAL" in result.text, result.text
    _assert_unwritten(db_session, job_id)


def test_concurrent_duplicate_requests_commit_exactly_one_plan(db_session):
    from app.db.database import SessionLocal
    job_id = _seed_current_job(db_session)
    reviewed_master = master_revision(db_session, job_id)
    async def one():
        with SessionLocal() as db:
            return await ApproveActivatePlanUseCase(
                SqlJobRepo(db, commit_on_write=False), SqlPlanWriter(db, commit_on_write=False),
                SqlActivationTransaction(db),
            ).execute(ApprovalDecision(job_id=job_id, doctor_id=7, clinic_id=1,
                kind=ApprovalDecisionKind.APPROVE, expected_edit_count=0, expected_master_revision=reviewed_master), expected_patient_id=1)
    async def run():
        return await asyncio.gather(one(), one())
    outcomes = asyncio.run(run())
    assert len({o.receipt.plan_id for o in outcomes}) == 1
    assert sorted(o.receipt.replayed for o in outcomes) == [False, True]
    assert db_session.execute(text("SELECT count(*) FROM rehab_plans")).scalar() == 1
    assert db_session.execute(text("SELECT count(*) FROM plan_activation_receipts")).scalar() == 1


@pytest.mark.parametrize("expected_revision", [0, None])
def test_editor_that_loaded_before_activation_cannot_overwrite_approved_job(db_session, expected_revision):
    from app.db.database import SessionLocal
    job_id = _seed_current_job(db_session)
    reviewed_master = master_revision(db_session, job_id)
    async def run():
        with SessionLocal() as editor_db, SessionLocal() as activate_db:
            editor = SqlJobRepo(editor_db)
            snapshot = await editor.get(job_id=job_id, doctor_id=7, clinic_id=1)
            assert snapshot.status == "succeeded"
            await ApproveActivatePlanUseCase(
                SqlJobRepo(activate_db, commit_on_write=False), SqlPlanWriter(activate_db, commit_on_write=False),
                SqlActivationTransaction(activate_db),
            ).execute(ApprovalDecision(job_id=job_id, doctor_id=7, clinic_id=1,
                kind=ApprovalDecisionKind.APPROVE, expected_edit_count=0, expected_master_revision=reviewed_master), expected_patient_id=1)
            return await editor.update_result(job_id=job_id, doctor_id=7, clinic_id=1,
                expected_edit_count=expected_revision, result={"unexpected": "late edit"})
    assert asyncio.run(run()) == -2
    db_session.expire_all()
    job = db_session.get(PlanGenerationJob, job_id)
    assert job.status == "approved" and job.edit_count == 0
    assert "unexpected" not in job.result_json


def test_deadlock_retries_entire_operation_once_without_partial_commits(client, db_session, monkeypatch):
    job_id = _seed_current_job(db_session)
    original = SqlPlanWriter._write_sync
    calls = []
    class RetryableConflict(Exception):
        sqlstate = "40P01"
    def once(self, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RetryableConflict("Injected transaction deadlock")
        return original(self, **kwargs)
    monkeypatch.setattr(SqlPlanWriter, "_write_sync", once)
    result = client.post(_url(job_id), json={**review_fields(client, job_id), **_body()})
    assert result.status_code == 201, result.text
    assert len(calls) == 2
    assert db_session.execute(text("SELECT count(*) FROM rehab_plans")).scalar() == 1
    assert db_session.execute(text("SELECT count(*) FROM plan_activation_receipts")).scalar() == 1
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_events WHERE event_type='approval_claimed'")).scalar() == 1


def test_reviewed_clinical_text_is_not_truncated_in_patient_rows(client, db_session):
    from app.models.patient_medication import PatientMedication
    job_id = _seed_current_job(db_session)
    job = db_session.get(PlanGenerationJob, job_id)
    plan = copy.deepcopy(job.result_json)
    long_text = ("Reviewed clinical instruction; " * 225) + "END OF REVIEWED INSTRUCTION"
    long_name = "Clinical movement description " * 12
    long_url = "https://example.org/demo.mp4?reference=" + "a" * 700
    phase = plan["phases"][0]
    phase.update(phase_name=long_name, goal=long_text, entry_criteria=long_text,
                 progression_criteria=long_text, regression_criteria=long_text)
    exercise = phase["exercises"][0]
    exercise.update(name=long_name, instructions=long_text, precautions=long_text,
                    contraindications=long_text, frequency="Clinical scheduling instruction " * 5,
                    video_url=long_url, evidence_source=long_text)
    med = plan["medication_schedule"][0]
    med.update(medication=long_name, dose="Reviewed dose qualifier " * 12,
               frequency="Reviewed medication frequency " * 12, instructions=long_text)
    job.result_json = current_presentations(plan); db_session.commit()
    # The exercise's URL is neither a doctor-confirmed preview nor a reviewed
    # registry video, so approval asks about it (approval_use_case media
    # questions) and the doctor answers it: accepted without a video.
    response = client.post(_url(job_id), json={**review_fields(client, job_id), **_body(media_accepted_without_video=["phases.0.exercises.0"])})
    assert response.status_code == 201, response.text
    phase_row = db_session.execute(text("SELECT phase_name, clinical_goals, entry_criteria, exit_criteria, "
        "regression_criteria FROM rehab_phases WHERE phase_number=1")).first()
    assert tuple(phase_row) == (long_name, long_text, long_text, long_text, long_text)
    row = db_session.execute(text("SELECT exercise_name, exercise_description, precautions, contraindications, "
        "frequency, video_url, evidence_source FROM plan_exercises ORDER BY id LIMIT 1")).first()
    # Every reviewed text arrives whole; the unreviewed URL never reaches the
    # patient's row (plan_writer._media_for_exercise: a URL cannot substitute for
    # content review).
    assert tuple(row) == (long_name, long_text, long_text, long_text, exercise["frequency"], None, long_text)
    assert db_session.execute(text("SELECT exercise_name FROM daily_tasks ORDER BY id LIMIT 1")).scalar() == long_name
    proposed = db_session.query(PatientMedication).first()
    assert proposed.drug_name == long_name.strip() and proposed.dose == med["dose"]
    assert proposed.frequency == med["frequency"]
    assert proposed.notes.startswith("Clock schedule requires clinician configuration.\n")
    preserved = json.loads(proposed.notes.split("\n", 1)[1])
    assert preserved == {key: med[key] for key in ("time", "dose_times", "frequency", "duration", "instructions", "notes") if key in med}
    assert preserved["instructions"] == long_text
    assert proposed.schedule_source_json["source"] == preserved
    assert proposed.dose_times == []
    assert proposed.intended_indication == long_text
    assert proposed.reconciliation_status == "pending" and proposed.is_active is False
