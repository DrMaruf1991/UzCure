"""POST /api/plans/jobs/{id}/retry resumes the same job (program C5)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper DoctorPatient refers to
from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import get_db
from app.features.plan_generation.api.routes import router
from app.models.doctor_patient import DoctorPatient
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_episode import PlanGenerationEpisode
from tests.fixture_schema import create_tables

_CHECKPOINT = {
    "identity": {"job_id": "failed-job"},
    "entries": {
        "llm:assess_patient_context:aaa": {"state": "complete", "attempts": 1, "call_id": 1},
        "llm:author_grounded_rehabilitation_plan:bbb": {
            "state": "failed",
            "attempts": 3,
            "error_type": "TimeoutError",
        },
    },
}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(
        "app.features.plan_generation.api.routes.schedule_job", lambda job_id, payload: None
    )
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationEpisode.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            DoctorPatient.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    # The production envelope: {"success": false, "error": {"code", ...}}. A bare
    # app renders {"detail": ...} and would pass a test production clients fail.
    from app.core.exception_handler import register_exception_handlers

    register_exception_handlers(app)
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=7, role="doctor"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    yield TestClient(app), factory
    engine.dispose()


def _failed(
    factory,
    *,
    failure_class: str = "transient",
    job_id: str = "failed-job",
    error_code: str = "PROVIDER_TIMEOUT",
    patient_id: int | None = None,
    checkpoint: dict | None = _CHECKPOINT,
) -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=7,
                clinic_id=11,
                patient_id=patient_id,
                request_payload={"output_language": "en"},
                request_hash=f"h-{job_id}",
                status="failed",
                progress_step="author_grounded_rehabilitation_plan",
                error_code=error_code,
                failure_class=failure_class,
                candidate_checkpoint_json=checkpoint,
                attempt_count=1,
                completed_at=datetime.now(timezone.utc),
            )
        )
        db.commit()


def test_retry_requeues_the_same_job_and_resets_only_the_failed_layer(api):
    client, factory = api
    _failed(factory)
    with factory() as db:
        # Only Assess was paid; Author failed before dispatch. Another job's
        # later call cannot affect this job's floor or remaining two slots.
        db.add_all(
            PlanGenerationCall(job_id=job_id, stage="assess_patient_context", outcome="completed")
            for job_id in ("failed-job", "other-job")
        )
        db.commit()
    response = client.post("/api/plans/jobs/failed-job/retry")
    assert response.status_code == 202, response.text
    assert response.json()["job_id"] == "failed-job"
    assert response.json()["status"] == "queued"
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        assert (row.status, row.error_code, row.failure_class) == ("queued", None, None)
        assert row.candidate_checkpoint_json["entries"] == {
            "llm:assess_patient_context:aaa": {"state": "complete", "attempts": 1, "call_id": 1}
        }, (
            "the completed layer is kept to replay free; the failed layer's state and attempts are gone"
        )
        (retry,) = db.query(PlanGenerationEvent).filter_by(
            job_id="failed-job", event_type="manual_retry"
        )
        assert retry.meta == {
            "retry": 1,
            "reset_calls": [
                {
                    "key": "llm:author_grounded_rehabilitation_plan:bbb",
                    "attempts": 3,
                    "error_type": "TimeoutError",
                }
            ],
            # C2's episode boundary: the job's highest call id, not another job's.
            "call_floor": 1,
            "reset_from": "authoring",
        }


# The three-request cap: an unsent author + verify need two slots left.
@pytest.mark.parametrize("spent, expected", [(2, 409), (1, 202)])
def test_retry_admission_reserves_author_and_verifier_before_reset(api, spent, expected):
    client, factory = api
    _failed(factory)
    with factory() as db:
        db.add_all(
            PlanGenerationCall(job_id="failed-job", stage="unattributed", outcome="completed")
            for _ in range(spent)
        )
        db.commit()
        before = db.get(PlanGenerationJob, "failed-job").candidate_checkpoint_json
    assert client.get("/api/plans/jobs/failed-job").json()["retryable"] is (expected == 202)
    response = client.post("/api/plans/jobs/failed-job/retry")
    assert response.status_code == expected, response.text
    with factory() as db:
        assert db.query(PlanGenerationCall).count() == spent
        if expected == 409:
            row = db.get(PlanGenerationJob, "failed-job")
            assert row.status == "failed"
            assert row.candidate_checkpoint_json == before
            assert db.query(PlanGenerationEvent).count() == 0


@pytest.mark.parametrize("author_outcome", ["timeout", "pending"])
def test_a_paid_or_uncertain_author_is_not_reset_for_another_dispatch(api, author_outcome):
    client, factory = api
    _failed(factory)
    with factory() as db:
        db.add_all([
            PlanGenerationCall(job_id="failed-job", stage="assess_patient_context", outcome="completed"),
            PlanGenerationCall(job_id="failed-job", stage="author_grounded_rehabilitation_plan", outcome=author_outcome),
        ])
        db.commit()
    assert client.get("/api/plans/jobs/failed-job").json()["retryable"] is False
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 409
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        assert row.status == "failed"
        assert row.candidate_checkpoint_json == _CHECKPOINT
        assert db.query(PlanGenerationEvent).count() == 0
        assert db.query(PlanGenerationCall).count() == 2


def test_legacy_failed_repair_cannot_buy_calls_beyond_three(api):
    client, factory = api
    checkpoint = {
        "entries": {
            "llm:assess_patient_context:a": {"state": "complete"},
            "llm:author_grounded_rehabilitation_plan:b": {"state": "complete"},
            "llm:verify_complete_artifact:c": {"state": "complete"},
            "llm:repair_rejected_artifact_paths:d": {"state": "failed"},
        }
    }
    _failed(factory, checkpoint=checkpoint)
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        row.progress_step = "repair_rejected_artifact_paths"
        db.add_all(
            PlanGenerationCall(job_id="failed-job", stage="unattributed", outcome="completed")
            for _ in range(3)
        )
        db.commit()
    assert client.get("/api/plans/jobs/failed-job").json()["retryable"] is False
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 409
    with factory() as db:
        kept = db.get(PlanGenerationJob, "failed-job").candidate_checkpoint_json["entries"]
        assert kept == checkpoint["entries"]
        assert db.get(PlanGenerationJob, "failed-job").status == "failed"
        assert db.query(PlanGenerationEvent).count() == 0


def test_admission_rechecks_durable_spend_after_public_snapshot(api):
    client, factory = api
    _failed(factory)
    with factory() as db:
        db.add(PlanGenerationCall(job_id="failed-job", stage="assess_patient_context", outcome="completed"))
        db.commit()
    assert client.get("/api/plans/jobs/failed-job").json()["retryable"] is True
    with factory() as db:
        db.add(PlanGenerationCall(job_id="failed-job", stage="unattributed", outcome="pending"))
        db.commit()
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 409
    with factory() as db:
        assert db.get(PlanGenerationJob, "failed-job").status == "failed"
        assert db.query(PlanGenerationEvent).count() == 0


def test_a_verifier_refusal_of_the_authored_plan_resets_authoring_and_verification(api):
    client, factory = api
    authored = {
        "identity": {"job_id": "failed-job"},
        "entries": {
            "llm:assess_patient_context:aaa": {"state": "complete", "attempts": 1},
            "evidence:eee": {"articles": [], "audit": []},
            "llm:author_grounded_rehabilitation_plan:bbb": {"state": "complete", "attempts": 1},
            "llm:verify_complete_artifact:ccc": {"state": "complete", "attempts": 1},
        },
    }
    _failed(factory, error_code="CANDIDATE_TECHNICAL_FAILURE:claim_unverified", checkpoint=authored)
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 202
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        assert set(row.candidate_checkpoint_json["entries"]) == {
            "llm:assess_patient_context:aaa",
            "evidence:eee",
        }
        (retry,) = db.query(PlanGenerationEvent).filter_by(
            job_id="failed-job", event_type="manual_retry"
        )
        assert [reset["key"] for reset in retry.meta["reset_calls"]] == [
            "llm:author_grounded_rehabilitation_plan:bbb",
            "llm:verify_complete_artifact:ccc",
        ]


def test_a_contract_changed_job_is_retryable_and_its_retry_keeps_every_completed_call(api):
    """Owner decision OM-5: the retry carries every completed call forward under
    its own request hash; the new build re-buys only what it asks differently.
    It used to discard the whole checkpoint, re-buying every layer."""
    client, factory = api
    checkpoint = {
        "identity": {"job_id": "failed-job", "contract_hash": "build-1", "policy_hash": "p"},
        "entries": {
            **_CHECKPOINT["entries"],
            "retry:author_grounded_rehabilitation_plan": {"key": "bbb"},
            "evidence:eee": {"articles": [], "audit": []},
            "registry:vocabulary": {"body_regions": []},
        },
    }
    _failed(factory, error_code="CONTRACT_CHANGED", checkpoint=checkpoint)
    record = client.get("/api/plans/jobs/failed-job").json()
    assert (record["outcome_kind"], record["retryable"]) == ("technical", True)
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 202
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        assert row.status == "queued"
        kept = row.candidate_checkpoint_json
        assert set(kept["entries"]) == {"llm:assess_patient_context:aaa", "evidence:eee"}, (
            "a completed call was discarded, or a stale registry snapshot was kept"
        )
        assert kept["identity"]["contract_hash"] is None
        assert kept["identity"]["carried_forward_from_contract"] == "build-1"
        (retry,) = db.query(PlanGenerationEvent).filter_by(
            job_id="failed-job", event_type="manual_retry"
        )
        assert retry.meta == {
            "retry": 1,
            "checkpoint_carried_forward": "CONTRACT_CHANGED",
            "carried_calls": 1,
            "call_floor": 0,
            "reset_from": "understanding",
        }


@pytest.mark.parametrize(
    "error_code",
    [
        # C4: the empty evidence answer is checkpointed, so this job's retry cannot change it.
        "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND",
        # P1-T10: no fresh authoring binds an exercise a catalogue never offered.
        "CANDIDATE_TECHNICAL_FAILURE:registry_pool_empty",
    ],
)
def test_a_non_retryable_failure_is_refused(api, error_code):
    client, factory = api
    _failed(factory, failure_class="validation", error_code=error_code)
    response = client.post("/api/plans/jobs/failed-job/retry")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_NOT_RETRYABLE"


def test_retries_stop_at_the_configured_bound(api):
    client, factory = api
    _failed(factory)
    for _ in range(2):
        assert client.post("/api/plans/jobs/failed-job/retry").status_code == 202
        with factory() as db:
            db.query(PlanGenerationJob).filter_by(id="failed-job").update(
                {"status": "failed", "failure_class": "transient", "error_code": "PROVIDER_TIMEOUT"}
            )
            db.commit()
    third = client.post("/api/plans/jobs/failed-job/retry")
    assert third.status_code == 409
    assert third.json()["error"]["code"] == "RETRY_LIMIT_REACHED"


def test_a_retry_without_the_signed_policy_refuses_without_changing_the_job(api, monkeypatch, caplog):
    """Missing policy is an immediate typed refusal, not a new queued attempt."""
    from app.features.plan_generation.infrastructure import configured_policy

    def unapproved():
        raise ValueError("Clinical policy approval hash is missing")

    monkeypatch.setattr(configured_policy, "require_generation_policy", unapproved)
    client, factory = api
    _failed(factory)
    with caplog.at_level("ERROR"):
        response = client.post("/api/plans/jobs/failed-job/retry")
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "CLINICAL_POLICY_NOT_APPROVED"
    with factory() as db:
        assert db.get(PlanGenerationJob, "failed-job").status == "failed"
    assert any(
        "code=CLINICAL_POLICY_NOT_APPROVED" in r.getMessage() and "route=retry" in r.getMessage()
        for r in caplog.records
    )


def test_retry_of_an_unknown_job_is_404(api):
    client, _ = api
    assert client.post("/api/plans/jobs/no-such-job/retry").status_code == 404


def test_a_retry_while_another_generation_is_in_flight_for_the_patient_is_a_conflict(api):
    client, factory = api
    _failed(factory, patient_id=5)
    with factory() as db:
        db.add(
            DoctorPatient(
                clinic_id=11, patient_id=5, doctor_id=7, role="specialist", status="active"
            )
        )
        db.add(
            PlanGenerationJob(
                id="in-flight",
                doctor_id=8,
                clinic_id=11,
                patient_id=5,
                request_payload={"output_language": "en"},
                request_hash="h-in-flight",
                status="running",
                # Older than the failed job, so only the single-flight index refuses.
                created_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )
        )
        db.commit()
    response = client.post("/api/plans/jobs/failed-job/retry")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "PATIENT_GENERATION_IN_PROGRESS"
    with factory() as db:
        row = db.get(PlanGenerationJob, "failed-job")
        assert (row.status, row.candidate_checkpoint_json) == ("failed", _CHECKPOINT)
        assert not db.query(PlanGenerationEvent).filter_by(event_type="manual_retry").count()


@pytest.mark.parametrize(
    "newer_status,refused",
    [
        ("succeeded", True),
        ("needs_clinician_input", True),
        ("queued", True),
        ("running", True),
        ("approving", True),
        ("approved", True),
        # The doctor's verdict on the newer plan does not make this older
        # request current again: a new generation is the way forward.
        ("rejected", True),
        ("failed", False),
        ("cancelled", False),
    ],
)
def test_a_retry_is_refused_once_a_newer_generation_exists_for_the_patient(
    api, newer_status, refused
):
    # Replaying an old assessment beside a newer plan invites approving a stale one.
    client, factory = api
    _failed(factory, patient_id=5)
    with factory() as db:
        db.add(
            DoctorPatient(
                clinic_id=11, patient_id=5, doctor_id=7, role="specialist", status="active"
            )
        )
        db.add(
            PlanGenerationJob(
                id="newer",
                doctor_id=8,
                clinic_id=11,
                patient_id=5,
                request_payload={"output_language": "en"},
                request_hash="h-newer",
                status=newer_status,
                created_at=datetime.now(timezone.utc) + timedelta(minutes=1),
            )
        )
        db.commit()
    response = client.post("/api/plans/jobs/failed-job/retry")
    if refused:
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "JOB_SUPERSEDED"
    else:
        assert response.status_code == 202, response.text


def test_a_second_click_answers_the_same_queued_retry(api):
    client, factory = api
    _failed(factory)
    first = client.post("/api/plans/jobs/failed-job/retry")
    second = client.post("/api/plans/jobs/failed-job/retry")
    assert (first.status_code, second.status_code) == (202, 202), second.text
    assert (second.json()["job_id"], second.json()["status"]) == ("failed-job", "queued")
    with factory() as db:
        assert db.query(PlanGenerationEvent).filter_by(event_type="manual_retry").count() == 1


def test_a_re_click_after_the_dispatcher_claimed_the_retry_answers_the_same_job(api):
    # A lost 202 or a second tab: the job is already retrying, not refused.
    import asyncio

    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    client, factory = api
    _failed(factory)
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 202
    with factory() as db:
        assert asyncio.run(SqlJobRepo(db).mark_running(job_id="failed-job")) is True
    again = client.post("/api/plans/jobs/failed-job/retry")
    assert again.status_code == 202, again.text
    assert (again.json()["job_id"], again.json()["status"]) == ("failed-job", "running")
    with factory() as db:
        assert db.query(PlanGenerationEvent).filter_by(event_type="manual_retry").count() == 1


def test_an_hour_old_job_cannot_buy_a_new_retry_deadline(api):
    client, factory = api
    _failed(factory)
    with factory() as db:
        db.query(PlanGenerationJob).filter_by(id="failed-job").update(
            {"created_at": datetime.now(timezone.utc) - timedelta(hours=1)}
        )
        db.commit()
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 409
    with factory() as db:
        assert db.get(PlanGenerationJob, "failed-job").status == "failed"
        assert db.query(PlanGenerationEvent).filter_by(event_type="manual_retry").count() == 0


def test_the_job_record_adds_outcome_kind_and_retryable_and_keeps_failure_class(api):
    client, factory = api
    _failed(factory)
    _failed(
        factory,
        failure_class="validation",
        job_id="bad-case",
        error_code="CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND",
    )
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id="held",
                doctor_id=7,
                clinic_id=11,
                patient_id=None,
                request_payload={"output_language": "en"},
                request_hash="h-held",
                status="needs_clinician_input",
                progress_step="done",
            )
        )
        db.commit()
    technical = client.get("/api/plans/jobs/failed-job").json()
    assert (technical["failure_class"], technical["outcome_kind"], technical["retryable"]) == (
        "transient",
        "technical",
        True,
    ), "failure_class keeps today's values for the web and mobile clients (C3)"
    refused = client.get("/api/plans/jobs/bad-case").json()
    assert (refused["failure_class"], refused["outcome_kind"], refused["retryable"]) == (
        "validation",
        "technical",
        False,
    )
    held = client.get("/api/plans/jobs/held").json()
    assert (held["outcome_kind"], held["retryable"]) == ("clinical", None)


def test_a_clinically_classed_failure_is_never_offered_a_retry(api):
    client, factory = api
    _failed(
        factory, failure_class="clinical", job_id="wrong-side", error_code="LATERALITY_MISMATCH"
    )
    assert client.get("/api/plans/jobs/wrong-side").json()["retryable"] is False
    response = client.post("/api/plans/jobs/wrong-side/retry")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "JOB_NOT_RETRYABLE"


def test_the_record_shows_a_self_report_only_on_a_failed_or_held_job(api):
    client, factory = api
    report = {"stage_reached": "author_grounded_rehabilitation_plan"}
    _failed(factory)
    with factory() as db:
        db.query(PlanGenerationJob).filter_by(id="failed-job").update(
            {"failure_trace_json": {"self_report": report}}
        )
        db.commit()
    assert client.get("/api/plans/jobs/failed-job").json()["self_report"] == report
    assert client.post("/api/plans/jobs/failed-job/retry").status_code == 202
    # The trace stays as forensic data; the failed attempt's account does not
    # describe the retry, nor a later success.
    for status, shown in (
        ("queued", False),
        ("running", False),
        ("succeeded", False),
        ("needs_clinician_input", True),
    ):
        with factory() as db:
            db.query(PlanGenerationJob).filter_by(id="failed-job").update({"status": status})
            db.commit()
            assert db.get(PlanGenerationJob, "failed-job").failure_trace_json == {
                "self_report": report
            }
        assert client.get("/api/plans/jobs/failed-job").json()["self_report"] == (
            report if shown else None
        ), status
