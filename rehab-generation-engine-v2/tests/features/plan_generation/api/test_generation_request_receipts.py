"""Real Postgres transaction/concurrency checks; no model calls or production DB."""
# Imported pytest fixtures intentionally share names with test parameters.
# ruff: noqa: F401,F811
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import copy
import os
import threading

import pytest
from sqlalchemy import event, text

from tests.features.plan_generation.api.test_approval import _disable_rate_limit, _seed_fk_targets, client, db_session
from app.db.database import SessionLocal
from app.features.plan_generation.api.routes import _hash_payload
from app.features.plan_generation.infrastructure.request_receipts import enqueue_submission, SubmissionIntentConflict
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"), reason="Requires dedicated PostgreSQL",
)]

BODY = {"patient_id": 1, "case_history_text": "Complete chronic stroke history, right arm weakness, no acute change. Walks with a cane indoors, lives with family, blood pressure controlled, goal is independent dressing and safe community walking.", "output_language": "en"}


@pytest.fixture(autouse=True)
def _pg_truncate_between_tests():
    # These tests only write this exact graph. Avoid TRUNCATE ... CASCADE
    # rewriting hundreds of untouched clinical relations on Docker/Windows.
    yield
    if "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"):
        return
    from tests.conftest import assert_safe_destructive_target
    from app.db.database import engine
    assert_safe_destructive_target(engine)
    with engine.begin() as conn:
        for table in (
            "plan_generation_request_receipts", "plan_generation_events", "plan_generation_jobs",
            "plan_generation_episodes", "clinical_documents", "doctor_patient", "patients", "doctors", "users", "clinics",
        ):
            conn.execute(text(f"DELETE FROM {table}"))


@pytest.fixture(autouse=True)
def assigned(_seed_fk_targets):
    with SessionLocal() as db:
        db.execute(text("INSERT INTO doctor_patient (clinic_id, patient_id, doctor_id, role, status) VALUES (1,1,7,'specialist','active') ON CONFLICT DO NOTHING"))
        db.commit()


def post(client, key, **changes):
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post("/api/plans/jobs", json={**BODY, **changes}, headers=headers)


def test_unapproved_policy_refuses_fresh_admission_and_records_nothing(client, db_session, monkeypatch):
    from app.features.plan_generation.infrastructure import configured_policy

    def unapproved():
        raise ValueError("Clinical policy approval hash is missing")

    monkeypatch.setattr(configured_policy, "require_generation_policy", unapproved)
    # Admission refuses (be8f235). Under the immutable submission deadline (v1188)
    # a job queued until a policy is approved could only expire; the doctor is
    # told at once instead, in four languages (refusal.CLINICAL_POLICY_NOT_APPROVED).
    # Nothing is recorded, so the same intent is admitted once a policy governs.
    from app.features.plan_generation.jobs import worker

    response = post(client, "unapproved-policy")
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "CLINICAL_POLICY_NOT_APPROVED"
    assert db_session.query(PlanGenerationJob).count() == 0
    assert db_session.query(PlanGenerationRequestReceipt).count() == 0
    assert worker._policy_allows_claims() is False  # nothing is claimed, so nothing is paid


def test_policy_withdrawal_does_not_hide_a_durable_receipt(client, db_session, monkeypatch):
    from app.features.plan_generation.infrastructure import configured_policy

    original = post(client, "approved-at-submission")
    assert original.status_code == 202, original.text

    def unapproved():
        raise ValueError("Clinical policy approval has been withdrawn")

    monkeypatch.setattr(configured_policy, "require_generation_policy", unapproved)
    replay = post(client, "approved-at-submission")
    assert replay.status_code == 202, replay.text
    assert replay.json()["job_id"] == original.json()["job_id"]
    assert replay.json()["replayed"] is True
    assert db_session.query(PlanGenerationJob).count() == 1


@pytest.mark.parametrize("terminal", ["succeeded", "failed", "cancelled", "needs_clinician_input", "approved"])
def test_same_intent_replays_terminal_job_and_original_chart_without_recapture(client, db_session, monkeypatch, terminal):
    first = post(client, "intent-1")
    assert first.status_code == 202, first.text
    jid = first.json()["job_id"]
    job = db_session.get(PlanGenerationJob, jid)
    snapshot = copy.deepcopy(job.request_payload["patient_context_snapshot"])
    job.status = terminal
    db_session.commit()
    async def must_not_capture(*args, **kwargs):
        raise AssertionError("A transport retry must not reload the chart")
    monkeypatch.setattr("app.features.plan_generation.api.routes.assemble_patient360_snapshot", must_not_capture)
    again = post(client, "intent-1")
    assert again.status_code == 202 and again.json()["job_id"] == jid, again.text
    assert again.json()["status"] == terminal and again.json()["replayed"] is True
    assert first.json()["replayed"] is False
    db_session.expire_all()
    assert db_session.get(PlanGenerationJob, jid).request_payload["patient_context_snapshot"] == snapshot
    assert db_session.query(PlanGenerationJob).count() == 1


def test_same_key_changed_client_body_conflicts_and_does_not_capture_or_bill(client, db_session, monkeypatch):
    assert post(client, "intent-1").status_code == 202
    async def must_not_capture(*args, **kwargs):
        raise AssertionError("A conflicting key must stop before chart capture")
    monkeypatch.setattr("app.features.plan_generation.api.routes.assemble_patient360_snapshot", must_not_capture)
    conflict = post(client, "intent-1", case_history_text=BODY["case_history_text"] + " Updated dose 5 mg.")
    assert conflict.status_code == 409, conflict.text
    assert "SUBMISSION_INTENT_CONFLICT" in conflict.text
    assert db_session.query(PlanGenerationJob).count() == 1


def test_different_keys_alias_active_job_and_each_survives_completion(client, db_session):
    first, second = post(client, "intent-a"), post(client, "intent-b")
    # C6: a new key for the patient's running job joins it (200, joined); it
    # expected 202 replayed from before C6 (PostgreSQL-only, never run there).
    assert first.status_code == 202 and second.status_code == 200, (first.text, second.text)
    jid = first.json()["job_id"]
    assert second.json()["job_id"] == jid
    assert second.json()["joined"] is True
    assert db_session.query(PlanGenerationRequestReceipt).count() == 2
    db_session.get(PlanGenerationJob, jid).status = "succeeded"
    db_session.commit()
    assert post(client, "intent-b").json()["job_id"] == jid


def test_new_intent_joins_approval_without_superseding_episode(client, db_session):
    from app.models.plan_generation_episode import PlanGenerationEpisode
    first = post(client, "approval-original")
    assert first.status_code == 202, first.text
    job = db_session.get(PlanGenerationJob, first.json()["job_id"])
    job.status = "approving"
    db_session.commit()
    second = post(client, "approval-new-intent")
    assert second.status_code == 200 and second.json()["joined"] is True, second.text  # C6 join
    assert second.json()["job_id"] == job.id
    assert second.json()["status"] == "approving"
    assert db_session.query(PlanGenerationJob).count() == 1
    assert db_session.get(PlanGenerationEpisode, job.episode_id).status == "open"


@pytest.mark.parametrize("winner", ["refresh", "approval"])
def test_refresh_and_approval_share_the_patient_transaction_lock(client, db_session, winner):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.services import generation_episode
    from app.models.plan_generation_episode import PlanGenerationEpisode
    first = post(client, "race-original")
    assert first.status_code == 202, first.text
    jid = first.json()["job_id"]
    job = db_session.get(PlanGenerationJob, jid)
    job.status = "succeeded"
    db_session.commit()
    episode_id = job.episode_id
    started, finished = threading.Event(), threading.Event()

    def second_transaction():
        with SessionLocal() as other:
            started.set()
            try:
                if winner == "refresh":
                    return asyncio.run(SqlJobRepo(other).claim_for_approval(
                        job_id=jid, doctor_id=7, clinic_id=1, expected_edit_count=0))
                with pytest.raises(generation_episode.GenerationEpisodeError, match="in progress"):
                    generation_episode.open_or_join(other, patient_id=1, clinic_id=1, user_id=7, force_fresh=True)
                other.rollback()
                return "refused"
            finally:
                finished.set()

    with SessionLocal() as owner, ThreadPoolExecutor(max_workers=1) as executor:
        generation_episode._lock_patient_for_episode(owner, patient_id=1)
        if winner == "approval":
            assert asyncio.run(SqlJobRepo(owner, commit_on_write=False).claim_for_approval(
                job_id=jid, doctor_id=7, clinic_id=1, expected_edit_count=0))
        task = executor.submit(second_transaction)
        assert started.wait(5)
        assert not finished.wait(0.2), "the competing transaction did not wait for the patient lock"
        if winner == "refresh":
            next_episode, _, new = generation_episode.open_or_join(
                owner, patient_id=1, clinic_id=1, user_id=7, force_fresh=True)
            assert new and next_episode.id != episode_id
        owner.commit()
        assert task.result(timeout=10) == (False if winner == "refresh" else "refused")
    db_session.expire_all()
    assert db_session.get(PlanGenerationEpisode, episode_id).status == ("superseded" if winner == "refresh" else "open")
    assert db_session.get(PlanGenerationJob, jid).status == ("succeeded" if winner == "refresh" else "approving")


def test_fresh_intent_after_terminal_job_opens_new_episode(client, db_session):
    first = post(client, "intent-a")
    assert first.status_code == 202, first.text
    old = db_session.get(PlanGenerationJob, first.json()["job_id"])
    old_episode = old.episode_id
    old.status = "succeeded"
    db_session.commit()
    second = post(client, "intent-b")
    assert second.status_code == 202 and second.json()["job_id"] != old.id, second.text
    new = db_session.get(PlanGenerationJob, second.json()["job_id"])
    assert new.episode_id != old_episode and new.attempt_index == 1
    assert db_session.execute(text("SELECT supersedes_episode_id FROM plan_generation_episodes WHERE id=:id"), {"id": new.episode_id}).scalar() == old_episode


def test_document_source_snapshot_is_complete_and_replay_never_recaptures_changed_text(client, db_session):
    from app.models.clinical_document import ClinicalDocument

    original = "  Историческая выписка\n" + "клинический документ " * 6000 + "\nFINAL: LEFT ankle; dose 2.5 mg.  "
    document = ClinicalDocument(patient_id=1, clinic_id=1, uploaded_by_user_id=7,
        original_filename="clinical-source.txt", content_type="text/plain", file_size_bytes=len(original.encode()),
        sha256="a" * 64, extraction_method="text", extracted_text=original)
    db_session.add(document)
    db_session.commit()
    first = post(client, "document-intent", document_id=document.id)
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    row = db_session.get(PlanGenerationJob, job_id)
    captured = {source["source_id"]: source["text"] for source in row.request_payload["patient_context_snapshot"]["sources"]}
    assert captured[f"document:{document.id}"] == original
    row.status = "succeeded"
    document.extracted_text = "Changed after the original intent was durably received"
    db_session.commit()
    replay = post(client, "document-intent", document_id=document.id)
    assert replay.status_code == 202 and replay.json()["job_id"] == job_id
    db_session.expire_all()
    kept = db_session.get(PlanGenerationJob, job_id).request_payload["patient_context_snapshot"]
    assert next(source["text"] for source in kept["sources"] if source["source_id"] == f"document:{document.id}") == original


def test_revoked_assignment_cannot_replay_a_receipt(client, db_session):
    assert post(client, "intent-a").status_code == 202
    db_session.execute(text("UPDATE doctor_patient SET status='completed', episode_ended_at=NOW()"))
    db_session.commit()
    assert post(client, "intent-a").status_code in (403, 404)
    assert db_session.query(PlanGenerationJob).count() == 1


@pytest.mark.parametrize("state", ["queued", "running", "succeeded", "failed", "needs_clinician_input"])
def test_read_only_receipt_recovers_existing_job_without_model_or_chart_work(client, db_session, monkeypatch, state):
    first = post(client, "read-only-intent")
    assert first.status_code == 202, first.text
    jid = first.json()["job_id"]
    db_session.get(PlanGenerationJob, jid).status = state
    db_session.commit()
    async def forbidden(*args, **kwargs):
        raise AssertionError("Reading a receipt cannot enqueue or capture a chart")
    monkeypatch.setattr("app.features.plan_generation.api.routes.enqueue_submission", forbidden)
    monkeypatch.setattr("app.features.plan_generation.api.routes.assemble_patient360_snapshot", forbidden)
    for _ in range(3):
        response = client.get("/api/plans/job-receipts/1", headers={"Idempotency-Key": "read-only-intent"})
        assert response.status_code == 200, response.text
        # P2-T7 put `joined` on every JobEnqueuedResponse; reading your own
        # receipt joins nothing.
        assert response.json() == {
            "job_id": jid,
            "status": state,
            "replayed": True,
            "joined": False,
            "reused": False,
            "documents_not_attached": [],
        }
    assert db_session.query(PlanGenerationJob).count() == 1
    assert db_session.query(PlanGenerationRequestReceipt).count() == 1


def test_unknown_receipt_read_creates_nothing(client, db_session):
    response = client.get("/api/plans/job-receipts/1", headers={"Idempotency-Key": "not-submitted"})
    assert response.status_code == 404
    assert db_session.query(PlanGenerationJob).count() == 0
    assert db_session.query(PlanGenerationRequestReceipt).count() == 0


def test_receipt_read_requires_current_assignment(client, db_session):
    assert post(client, "read-only-intent").status_code == 202
    db_session.execute(text("UPDATE doctor_patient SET status='completed', episode_ended_at=NOW()"))
    db_session.commit()
    assert client.get("/api/plans/job-receipts/1", headers={"Idempotency-Key": "read-only-intent"}).status_code in (403, 404)


@pytest.mark.parametrize("scope", [{"doctor_id": 8}, {"clinic_id": 2}, {"patient_id": 2}])
def test_receipt_reader_never_crosses_subject_scope(client, db_session, scope):
    from app.features.plan_generation.infrastructure.request_receipts import read_submission_receipt
    assert post(client, "read-only-intent").status_code == 202
    assert read_submission_receipt(db_session, **({"doctor_id": 7, "clinic_id": 1, "patient_id": 1} | scope), idempotency_key="read-only-intent") is None


def test_receipt_failure_rolls_back_new_job_episode_and_event(client, db_session):
    def fail_insert(*args):
        raise RuntimeError("Injected receipt failure")
    event.listen(PlanGenerationRequestReceipt, "before_insert", fail_insert)
    try:
        result = post(client, "intent-a")
        # The global HTTP exception middleware converts this fault to a safe
        # 500; the important invariant is the durable transaction rolls back.
        assert result.status_code == 500, result.text
    finally:
        event.remove(PlanGenerationRequestReceipt, "before_insert", fail_insert)
    for table in ("plan_generation_jobs", "plan_generation_episodes", "plan_generation_events", "plan_generation_request_receipts"):
        assert db_session.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


def _concurrent(keys, *, changed_body=False):
    barrier = threading.Barrier(len(keys))
    def submit(index, key):
        with SessionLocal() as db:
            barrier.wait(timeout=10)
            async def prepare():
                payload = {"patient_id": 1, "doctor_id": 7, "clinic_id": 1, "case_history_text": BODY["case_history_text"], "output_language": "en"}
                return payload, _hash_payload(payload)
            try:
                result = asyncio.run(enqueue_submission(
                    db, doctor_id=7, clinic_id=1, idempotency_key=key,
                    client_request_hash=_hash_payload({"submitted": BODY, "change": index if changed_body else 0}),
                    prepare_payload=prepare,
                ))
                return (result.job_id, result.created)
            except SubmissionIntentConflict:
                return ("conflict", False)
    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        return list(pool.map(lambda pair: submit(*pair), enumerate(keys)))


@pytest.mark.parametrize("keys", [["same"] * 4, ["tab-a", "tab-b", "tab-c", "tab-d"], [None] * 4])
def test_concurrent_real_postgres_connections_create_one_job_and_durable_aliases(db_session, keys):
    results = _concurrent(keys)
    assert len({row[0] for row in results}) == 1
    assert sum(row[1] for row in results) == 1
    assert db_session.query(PlanGenerationJob).count() == 1
    assert db_session.query(PlanGenerationRequestReceipt).count() == len({key for key in keys if key is not None})
    assert db_session.execute(text("SELECT count(*) FROM plan_generation_episodes")).scalar() == 1


def test_concurrent_same_key_different_content_cannot_race_into_two_receipts(db_session):
    results = _concurrent(["same"] * 4, changed_body=True)
    assert sum(row[0] == "conflict" for row in results) == 3
    assert sum(row[1] for row in results) == 1
    assert db_session.query(PlanGenerationJob).count() == 1
    assert db_session.query(PlanGenerationRequestReceipt).count() == 1


def test_a_second_generate_for_a_patient_in_flight_answers_200_joined(client, db_session):
    first = post(client, "tab-a")
    second = post(client, "tab-b", case_history_text=BODY["case_history_text"] + " Pain is now 6/10.")
    assert first.status_code == 202, first.text
    assert second.status_code == 200, second.text
    assert second.json()["job_id"] == first.json()["job_id"]
    assert second.json()["joined"] is True
    assert db_session.query(PlanGenerationJob).count() == 1


def test_concurrent_different_requests_for_one_patient_create_one_job(db_session):
    barrier = threading.Barrier(4)

    def submit(index):
        with SessionLocal() as db:
            barrier.wait(timeout=10)

            async def prepare():
                payload = {
                    "patient_id": 1,
                    "doctor_id": 7,
                    "clinic_id": 1,
                    "case_history_text": f"{BODY['case_history_text']} Variant {index}.",
                    "output_language": "en",
                }
                return payload, _hash_payload(payload)

            result = asyncio.run(
                enqueue_submission(
                    db,
                    doctor_id=7,
                    clinic_id=1,
                    idempotency_key=f"tab-{index}",
                    client_request_hash=_hash_payload({"variant": index}),
                    prepare_payload=prepare,
                )
            )
            return result.job_id, result.created, result.joined

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit, range(4)))
    assert len({job_id for job_id, _, _ in results}) == 1
    assert sum(created for _, created, _ in results) == 1
    assert sum(joined for _, _, joined in results) == 3
    assert db_session.query(PlanGenerationJob).count() == 1
