"""Patient education needs current evidence and clinician review, not a badge."""

from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from tests.unit.test_scheduled_jobs_stay_off_the_event_loop import _ThreadRecordingSession, notified  # noqa: F401


@pytest.mark.parametrize("slot", ["midday", "evening"])
async def test_legacy_card_is_not_delivered_without_reviewed_evidence(monkeypatch, notified, slot):  # noqa: F811
    from app.services import notification_jobs

    card = SimpleNamespace(
        id=123,
        patient_id=3,
        title_en="Unreviewed clinical advice",
        content_en="Change exercise.",
        firewall_status="PASSED",
    )
    db = _ThreadRecordingSession(
        RehabPlan=[SimpleNamespace(id=8, patient_id=3)],
        Patient=[SimpleNamespace(id=3, user_id=9, primary_language="en")],
        PatientEducationCard=[card],
    )
    monkeypatch.setattr(notification_jobs, "SessionLocal", lambda: db)
    await getattr(notification_jobs, f"patient_education_{slot}_delivery_job")()
    assert notified == []


def test_already_queued_static_advice_is_not_retried(monkeypatch):
    from app.services import notification_service as module
    from app.models.notification import Notification

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        user_id=9, push_enabled=True, push_token="fixture", push_platform="android"
    )
    monkeypatch.setattr(module, "resolve_user_lang", lambda db, user: "en")
    notification = Notification(
        id=123,
        user_id=9,
        patient_id=3,
        title="Legacy advice",
        body="Unreviewed clinical instruction",
        notification_type="education_micro",
        delivery_state="queued",
        template_params={},
    )
    assert module.NotificationService(db).prepare_retry(notification) is None
    assert notification.delivery_error == "patient_evidence_review_required"


def test_legacy_direct_card_reader_requires_authority():
    from app.services.education_news_service import get_patient_education_cards

    card = SimpleNamespace(
        id=123,
        patient_id=3,
        firewall_status="PASSED",
        evidence_source="Claimed badge",
        source_url="https://example.org",
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
        card
    ]
    assert get_patient_education_cards(db, 3) == []


@pytest.fixture
def reviewed(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.services import patient_education_authority as a
    from app.models.patient_education_review import PatientEducationReview

    now = datetime.now(timezone.utc)
    card = SimpleNamespace(
        id=123,
        patient_id=3,
        title_en="Reviewed title",
        content_en="Reviewed text",
        firewall_status="PASSED",
        retraction_status="CLEAR",
    )
    evidence = {
        "PMID:1": {
            "evidence_id": "PMID:1",
            "title": "Retrieved source",
            "retraction_status": "CLEAR",
        }
    }
    plan = SimpleNamespace(id=8, status="active")
    job = SimpleNamespace(id="job", edit_count=1)
    review = PatientEducationReview(
        id=1,
        card_id=123,
        patient_id=3,
        clinic_id=4,
        plan_id=8,
        job_id="job",
        job_edit_count=1,
        plan_revision="revision",
        content_hash=a.card_content_hash(card),
        evidence_ids=["PMID:1"],
        evidence_hash=a.fingerprint(list(evidence.values())),
        reviewer_user_id=10,
        reviewed_at=now,
        valid_until=now + timedelta(days=1),
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.first.return_value = review
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=3, primary_language="en")
    monkeypatch.setattr(
        a, "_bound_context", lambda *args, **kwargs: (plan, job, evidence, "revision")
    )
    return a, db, card, review, plan, job, evidence


def test_content_bound_review_authorizes_exact_current_card(reviewed):
    a, db, card, *_ = reviewed
    assert a.card_is_authorized(db, card)


@pytest.mark.parametrize(
    "change",
    ["text", "locale", "source", "plan", "edit", "expiry", "revoke", "retracted", "missing_source"],
)
def test_stale_review_never_authorizes_changed_content_or_context(reviewed, change):
    from datetime import datetime, timedelta, timezone

    a, db, card, review, plan, job, evidence = reviewed
    if change == "text":
        card.content_en = "Different dose"
    if change == "locale":
        card.content_ru = "Changed translation"
    if change == "source":
        evidence["PMID:1"]["title"] = "Changed source"
    if change == "plan":
        plan.status = "blocked"
    if change == "edit":
        job.edit_count = 2
    if change == "expiry":
        review.valid_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    if change == "revoke":
        review.revoked_at = datetime.now(timezone.utc)
    if change == "retracted":
        card.retraction_status = "RETRACTED"
    if change == "missing_source":
        evidence.clear()
    assert not a.card_is_authorized(db, card)


@pytest.mark.parametrize("mutation", [None, "body", "patient", "template", "reference", "missing_cyrillic", "wrong_locale"])
def test_queued_text_must_match_reviewed_card_and_recipient(reviewed, monkeypatch, mutation):
    from app.models.notification import Notification
    from app.models.patient_education_card import PatientEducationCard
    from app.models.patient import Patient

    a, db, card, *_ = reviewed
    original_query = db.query

    def query(model):
        if model is PatientEducationCard:
            result = MagicMock()
            result.filter.return_value.first.return_value = card
            return result
        if model is Patient:
            result = MagicMock()
            result.filter.return_value.first.return_value = SimpleNamespace(
                id=3, primary_language="uz-cyrl" if mutation == "missing_cyrillic" else "ru" if mutation == "wrong_locale" else "en")
            return result
        return original_query(model)

    monkeypatch.setattr(db, "query", query)
    n = Notification(
        user_id=9,
        patient_id=3,
        notification_type="education_micro",
        reference_type="patient_education_card",
        reference_id=123,
        title=card.title_en,
        body=card.content_en,
    )
    if mutation == "body":
        n.body = "Unreviewed dose"
    if mutation == "patient":
        n.patient_id = 999
    if mutation == "template":
        n.template_key = "arbitrary"
    if mutation == "reference":
        n.reference_type = "unknown"
    assert a.notification_is_authorized(db, n) is (mutation is None)


def test_reviewed_card_without_requested_script_is_not_deliverable(reviewed):
    a, db, card, *_ = reviewed
    db.query.return_value.filter.return_value.first.return_value.primary_language = "uz-cyrl"
    assert not a.card_is_authorized(db, card)


def test_functional_reminder_does_not_require_clinical_education_review():
    from app.services.patient_education_authority import notification_is_authorized

    db = MagicMock()
    assert notification_is_authorized(db, SimpleNamespace(notification_type="appointment_reminder"))
    db.query.assert_not_called()


def test_legacy_notification_inbox_preserves_record_but_not_unreviewed_text():
    from app.api.endpoints.notifications import _serialize
    from app.models.notification import Notification

    n = Notification(
        id=123,
        user_id=9,
        notification_type="education_micro",
        title="Unreviewed dose",
        body="More unreviewed advice",
    )
    result = _serialize(n, MagicMock())
    assert result.id == 123
    assert "Unreviewed" not in result.title + result.body
    assert result.title == "Education awaiting review"


def test_new_router_rejects_unreviewed_clinical_event_before_any_channel(monkeypatch):
    from contextlib import nullcontext
    from app.services import notification_router as r

    db = MagicMock()
    router = r.UnifiedNotificationRouter(db)
    monkeypatch.setattr(router, "_resolve_target_user_id", lambda *args: 9)
    monkeypatch.setattr(r, "recipient_delivery_scope", lambda *args: nullcontext())
    result = router._stage_event(
        r.NotificationEvent(event_type="education_micro", patient_id=3, title="Unreviewed"),
        prepare_push=True,
    )
    assert result["channels_attempted"] == ["patient_evidence_review_required"]
    assert result["channels_succeeded"] == []
    db.add.assert_not_called()


@pytest.fixture
def review_http(tmp_path):
    from datetime import datetime, timedelta, timezone
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db.database import Base, get_db
    from app.api.deps import get_current_clinic_id, require_verified_doctor
    from app.api.endpoints.patient_education_review import router
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient_education_card import PatientEducationCard
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.application.candidate_pipeline import artifact_signature
    from tests.conftest_sqlite_helper import create_all_sqlite_safe
    from tests.support import ensure_plan_row

    engine = create_engine(
        f"sqlite:///{tmp_path}/education.db", connect_args={"check_same_thread": False}
    )
    create_all_sqlite_safe(engine, Base)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    now = datetime.now(timezone.utc)
    ensure_plan_row(
        session,
        plan_id=8,
        patient_id=3,
        clinic_id=4,
        doctor_id=10,
        is_current_version=True,
        is_approved=True,
        approved_at=now,
        approved_by_id=10,
    )
    session.add(DoctorPatient(patient_id=3, clinic_id=4, doctor_id=10, status="active"))
    from app.models.patient import Patient
    session.query(Patient).filter(Patient.id == 3).one().primary_language = "en"
    session.add(
        PatientEducationCard(
            id=123,
            patient_id=3,
            theme_type="custom",
            title_en="Custom reviewed text",
            content_en="Doctor authored text",
            firewall_status="PASSED",
            retraction_status="CLEAR",
        )
    )
    article = {
        "pmid": "12345",
        "title": "Actual retrieved passage",
        "passage": "Evidence excerpt for clinician review.",
        "retraction_status": "pubmed_current",
        "url": "https://pubmed.ncbi.nlm.nih.gov/12345/",
        "source": "pubmed",
    }
    artifact = {
        "evidence_pack": [
            {
                "evidence_id": "12345",
                "title": article["title"],
                "retraction_status": "pubmed_current",
            }
        ]
    }
    artifact["artifact_signature"] = artifact_signature(artifact)
    session.add(
        PlanGenerationJob(
            id="job",
            doctor_id=10,
            patient_id=3,
            clinic_id=4,
            plan_id=8,
            status="succeeded",
            approved_at=now,
            edit_count=1,
            request_payload={},
            request_hash="a" * 64,
            result_json={"__meta": {"artifact": artifact}},
            candidate_checkpoint_json={"entries": {"evidence:fixture": {"articles": [article]}}},
        )
    )
    session.commit()
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=10, role="doctor")
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[require_verified_doctor()] = lambda: user
    app.dependency_overrides[get_current_clinic_id] = lambda: 4
    with TestClient(app) as client:
        yield client, session, user, (now + timedelta(days=1)).isoformat()
    session.close()
    engine.dispose()


def test_http_review_roundtrip_is_bound_to_real_retrieved_passage_and_revocable(review_http):
    from app.services.patient_education_authority import card_is_authorized
    from app.models.patient_education_card import PatientEducationCard

    client, db, user, expiry = review_http
    path = "/patients/3/cards/123"
    card = db.get(PatientEducationCard, 123)
    assert not card_is_authorized(db, card)
    assert (
        client.get("/patients/3/cards").json()["cards"][0]["content"]["content_en"]
        == "Doctor authored text"
    )
    context = client.get(path + "/review-context", params={"plan_id": 8})
    assert context.status_code == 200, context.text
    context = context.json()
    assert context["evidence"][0]["passage"] == "Evidence excerpt for clinician review."
    payload = {
        "plan_id": 8,
        "expected_content_hash": context["content_hash"],
        "expected_plan_revision": context["plan_revision"],
        "evidence_ids": ["12345"],
        "valid_until": expiry,
        "reviewed_content_and_evidence": True,
    }
    assert (
        client.post(
            path + "/reviews", json={**payload, "reviewed_content_and_evidence": False}
        ).status_code
        == 422
    )
    assert (
        client.post(path + "/reviews", json={**payload, "evidence_ids": ["invented"]}).status_code
        == 409
    )
    response = client.post(path + "/reviews", json=payload)
    assert response.status_code == 201, response.text
    assert card_is_authorized(db, card)
    user.id = 11
    assert client.get("/patients/3/cards").status_code == 404
    user.id = 10
    assert client.get("/patients/999/cards").status_code == 404
    response = client.post(path + f"/reviews/{response.json()['review_id']}/revoke")
    assert response.status_code == 200, response.text
    assert not card_is_authorized(db, card)
    assert db.get(PatientEducationCard, 123).content_en == "Doctor authored text"


@pytest.mark.parametrize(
    "failure",
    ["citation_only", "mismatched_title", "changed_passage", "missing_source", "tampered_artifact"],
)
def test_http_review_refuses_missing_or_changed_evidence_lineage(review_http, failure):
    from copy import deepcopy
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.patient_education_card import PatientEducationCard
    from app.services.patient_education_authority import card_is_authorized

    client, db, user, expiry = review_http
    path = "/patients/3/cards/123"
    context = client.get(path + "/review-context", params={"plan_id": 8}).json()
    payload = {
        "plan_id": 8,
        "expected_content_hash": context["content_hash"],
        "expected_plan_revision": context["plan_revision"],
        "evidence_ids": ["12345"],
        "valid_until": expiry,
        "reviewed_content_and_evidence": True,
    }
    assert client.post(path + "/reviews", json=payload).status_code == 201
    job = db.get(PlanGenerationJob, "job")
    cp = deepcopy(job.candidate_checkpoint_json)
    row = cp["entries"]["evidence:fixture"]["articles"][0]
    if failure == "citation_only":
        row["passage"] = ""
    if failure == "mismatched_title":
        row["title"] = "Not the included source"
    if failure == "changed_passage":
        row["passage"] = "Different evidence"
    if failure == "missing_source":
        cp["entries"] = {}
    if failure == "tampered_artifact":
        result = deepcopy(job.result_json)
        result["__meta"]["artifact"]["evidence_pack"][0]["title"] = "Changed"
        job.result_json = result
    job.candidate_checkpoint_json = cp
    db.commit()
    assert not card_is_authorized(db, db.get(PatientEducationCard, 123))
    if failure != "changed_passage":
        assert client.get(path + "/review-context", params={"plan_id": 8}).status_code == 409


async def test_direct_notification_send_never_calls_provider_for_unreviewed_advice(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import AsyncMock
    from app.services import notification_service as module
    from app.services import notification_delivery_scope

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        user_id=9, push_enabled=True, push_token="fixture", push_platform="android"
    )
    monkeypatch.setattr(
        notification_delivery_scope, "recipient_delivery_scope", lambda *args: nullcontext()
    )
    monkeypatch.setattr(module, "resolve_user_lang", lambda *args: "en")
    service = module.NotificationService(db)
    monkeypatch.setattr(service, "_resolve_user_timezone", lambda *args: "UTC")
    provider = AsyncMock()
    monkeypatch.setattr(service, "_deliver", provider)
    result = await service.send_notification(
        user_id=9,
        patient_id=3,
        title="Unreviewed",
        body="Do this",
        notification_type="education_micro",
    )
    provider.assert_not_awaited()
    assert result["delivery_state"] == "skipped"
    assert db.add.call_args.args[0].delivery_error == "patient_evidence_review_required"


@pytest.mark.parametrize("slot", ["midday", "evening"])
def test_actual_scheduler_query_withholds_missing_cyrillic_variant_after_real_review(review_http, slot):
    from datetime import datetime, timedelta, timezone
    from app.models.patient import Patient
    from app.models.patient_education_card import PatientEducationCard
    from app.models.rehab_plan import RehabPlan
    from app.services.notification_jobs import _unread_card_for

    client, db, user, expiry = review_http
    card = db.get(PatientEducationCard, 123)
    card.slot_label = slot
    card.title_uz = "Stored Latin title"
    card.content_uz = "Stored Latin content"
    db.commit()
    path = "/patients/3/cards/123"
    context_response = client.get(path + "/review-context", params={"plan_id": 8})
    assert context_response.status_code == 200, context_response.text
    context = context_response.json()
    response = client.post(path + "/reviews", json={
        "plan_id": 8, "expected_content_hash": context["content_hash"],
        "expected_plan_revision": context["plan_revision"], "evidence_ids": ["12345"],
        "valid_until": expiry, "reviewed_content_and_evidence": True,
    })
    assert response.status_code == 201, response.text
    patient = db.get(Patient, 3)
    plan = db.get(RehabPlan, 8)
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    assert _unread_card_for(db, plan, slot, cutoff) == (patient, card)
    patient.primary_language = "uz-cyrl"
    db.commit()
    assert _unread_card_for(db, plan, slot, cutoff) is None
    assert db.get(PatientEducationCard, 123).content_uz == "Stored Latin content"
    patient.primary_language = "uz"
    db.commit()
    assert _unread_card_for(db, plan, slot, cutoff) == (patient, card)
