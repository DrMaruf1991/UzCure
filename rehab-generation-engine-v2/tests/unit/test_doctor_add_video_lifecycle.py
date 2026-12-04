"""ROOT V3 (owner media rules, 2026-10-11): a doctor's Add Video address is validated,
previewed, confirmed and delivered only with approval - or quarantined with the reason.

Staging (engine 61743d5): the Add Video preview admitted an address only when a
platform administrator had already recorded source rights for exactly that
address (media_permissions.authorize_source -> SourcePermissionRepository.
resolve_media_resource "An unambiguous recorded resource is required"), so every
real doctor address was refused 403; a refused or unplayable address left no
record, so nothing could say "quarantined, and why"; and a video added after the
plan was approved had no path at all (owned_job required status 'succeeded').

Invariant (doctor_media_url): every attempt is recorded with its authority
(recorded source rights, else the doctor's attestation of licence, attribution
and permission to show it to this patient) and a media_lifecycle status;
automatic checks quarantine an address with the failing check and never fetch an
unattested one; a confirmed video binds to the exact exercise and plan version
with its source host, attribution and licence status; it reaches the patient
only through an approved, published plan - after plan approval, only through
the recorded media-specific approval. No raw address reaches the client.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.application.media_binding import confirmed_media
from app.features.plan_generation.domain.media_lifecycle import (
    DELIVERED,
    DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
    DOCTOR_URL_PENDING_VALIDATION,
    DOCTOR_URL_PREVIEWABLE,
    DOCTOR_URL_QUARANTINED,
)
from app.features.plan_generation.infrastructure import doctor_media_url as dmu
from app.features.plan_generation.infrastructure import media_ingestion as ingest
from app.features.plan_generation.infrastructure import media_service as service
from app.models.audit_log import AuditLog
from app.models.plan_exercise import PlanExercise
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_media_import import PlanMediaImport
from app.models.plan_media_url_submission import PlanMediaUrlSubmission
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.features.plan_generation.api.test_approval import _synthetic_plan
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.fixture_schema import create_tables

PATH = "phases.0.exercises.0"
MP4 = b"\x00\x00\x00\x18ftypisom" + b"doctor-video" * 10
DOCTOR_URL = "https://clinic.example/videos/quad-set.mp4"
LICENSED_URL = "https://video.example/movie.mp4"
SCOPE = dict(job_id="add-video-job", doctor_id=7, clinic_id=1, patient_id=1, revision=0)
ATTESTED = dmu.DoctorAttestation(
    licence_basis="clinic_owned", attribution="Clinic physiotherapy team", patient_display_permitted=True,
)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for model in (PlanGenerationJob, PlanGenerationEpisode, PlanGenerationEvent, PlanGenerationCall,
                  PlanGenerationMedia, RehabPlan, PlanExercise, PlanMediaImport, PlanMediaUrlSubmission,
                  AuditLog, User):
        create_tables(engine, model)
    session = Session(engine)
    session.add(User(id=7, role="doctor"))
    plan = _synthetic_plan()
    plan["__meta"]["safety"] = {"media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]}
    session.add(PlanGenerationJob(
        id=SCOPE["job_id"], doctor_id=7, clinic_id=1, patient_id=1, request_hash="add-video",
        request_payload={}, status="succeeded", edit_count=0, result_json=current_presentations(plan),
    ))
    session.commit()
    from app.db.rls_session import reset_current_clinic, reset_current_user, set_current_clinic, set_current_user
    from tests.unit.media_permission_fixture import install_media_permissions

    # Source rights exist for ANOTHER address only: the doctor's address has none.
    install_media_permissions(session, url=LICENSED_URL, content=MP4)
    actor, clinic = set_current_user(7), set_current_clinic(1)
    monkeypatch.setattr(routes, "assert_patient_access", lambda db, user, patient_id, clinic_id: None)
    yield session
    reset_current_user(actor)
    reset_current_clinic(clinic)
    session.close()
    engine.dispose()


def _attempt(db, attestation=ATTESTED, url=DOCTOR_URL, **changes):
    submission = dmu.open_submission(db, source_url=url, exercise_path=PATH, attestation=attestation,
                                     **{**SCOPE, **changes})
    db.commit()
    return submission


def _preview(db, submission, content=MP4):
    _, fingerprint, _ = service.prepare_preview(
        db, source_url=DOCTOR_URL, exercise_path=PATH, submission_id=submission.id, **SCOPE)
    return service.persist_preview(
        db, source_url=DOCTOR_URL, exercise_path=PATH, fingerprint=fingerprint,
        imported=ingest.ImportedMedia(content, "video/mp4"), submission_id=submission.id, **SCOPE)


def _inspect(db, value, **scope):
    routes.read_content(db, job_id=SCOPE["job_id"], asset_id=value["asset_id"],
                        user=SimpleNamespace(id=7, role="doctor"), clinic_id=1, range_header=None)
    service.record_inspection(db, asset_id=value["asset_id"], preview_token=value["preview_token"],
                              exercise_path=PATH, **{**SCOPE, **scope})


def _confirm(db, value, **scope):
    return asyncio.run(service.confirm_preview(
        db, asset_id=value["asset_id"], preview_token=value["preview_token"], exercise_path=PATH,
        **{**SCOPE, **scope}))


def _no_raw_address(value):
    text = repr(value)
    assert "clinic.example" not in text.replace("'source_host': 'clinic.example'", "")
    assert "/media/exercise-videos/" not in text


@pytest.mark.parametrize("attestation,reason", [
    (None, "licence_not_attested"),
    (dmu.DoctorAttestation(licence_basis="open_licence", patient_display_permitted=True), "licence_not_attested"),
    (dmu.DoctorAttestation(licence_basis="clinic_owned", patient_display_permitted=False), "embedding_not_permitted"),
])
def test_an_unattested_address_is_quarantined_before_any_byte_is_fetched(db, attestation, reason):
    submission = _attempt(db, attestation)
    assert (submission.status, submission.quarantine_reason) == (DOCTOR_URL_QUARANTINED, reason)
    assert [e["status"] for e in submission.events] == [DOCTOR_URL_PENDING_VALIDATION, DOCTOR_URL_QUARANTINED]
    with pytest.raises(service.MediaBindingError):  # no recorded rights, no attestation: no preview
        service.prepare_preview(db, source_url=DOCTOR_URL, exercise_path=PATH, **SCOPE)
    assert db.query(PlanGenerationMedia).count() == 0


@pytest.mark.parametrize("url", ["http://clinic.example/a.mp4", "https://localhost/a.mp4",
                                 "https://user:pw@clinic.example/a.mp4", "https://clinic.example:8443/a.mp4"])
def test_a_refused_source_is_quarantined_source_not_permitted(db, url):
    submission = _attempt(db, url=url)
    assert (submission.status, submission.quarantine_reason) == (DOCTOR_URL_QUARANTINED, "source_not_permitted")


def test_an_attested_doctor_address_is_previewed_confirmed_and_bound_to_the_exact_plan_version(db):
    submission = _attempt(db)
    assert submission.status == DOCTOR_URL_PENDING_VALIDATION and submission.authority == dmu.DOCTOR_ATTESTATION
    value = _preview(db, submission)
    _no_raw_address(value)
    assert value["media_status"] == DOCTOR_URL_PREVIEWABLE and value["source_host"] == "clinic.example"
    assert value["preview_path"] == f"/plans/jobs/{SCOPE['job_id']}/media/{value['asset_id']}/content"
    db.refresh(submission)
    assert (submission.status, submission.asset_id) == (DOCTOR_URL_PREVIEWABLE, value["asset_id"])
    asset = db.get(PlanGenerationMedia, value["asset_id"])
    assert asset.doctor_attestation["licence_basis"] == "clinic_owned"
    assert "container_signature_mp4_or_webm" in asset.doctor_attestation["automatic_checks"]
    _inspect(db, value)
    confirmed = _confirm(db, value)
    _no_raw_address(confirmed)
    assert confirmed["media_status"] == DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL
    assert confirmed["edit_count"] == 1 and confirmed["media_approval_required"] is False
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    exercise = job.result_json["phases"][0]["exercises"][0]
    assert confirmed_media(job.result_json, PATH, exercise)
    record = job.result_json["__meta"]["confirmed_media"][PATH]
    assert record["association"] == "doctor_attested_url"
    assert (record["source_host"], record["licence_basis"], record["attribution"], record["licence_status"]) == (
        "clinic.example", "clinic_owned", "Clinic physiotherapy team", "doctor_attested")
    assert record["exercise_fingerprint"] == asset.exercise_fingerprint and record["confirmed_revision"] == 1
    db.refresh(submission)
    assert submission.status == DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL
    assert dmu.doctor_media_status(job.result_json, PATH, exercise, plan_approved=False) == (
        DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL)
    assert dmu.doctor_media_status(job.result_json, PATH, exercise, plan_approved=True) == DELIVERED


def test_a_confirmed_but_unapproved_doctor_video_never_reaches_the_patient(db):
    value = _preview(db, _attempt(db))
    _inspect(db, value)
    _confirm(db, value)
    with pytest.raises(HTTPException) as refused:
        routes.read_content(db, job_id=SCOPE["job_id"], asset_id=value["asset_id"],
                            user=SimpleNamespace(id=1, role="patient"), clinic_id=1, range_header=None)
    assert refused.value.status_code == 404


def test_tampered_bytes_lose_the_attested_authority(db):
    value = _preview(db, _attempt(db))
    db.get(PlanGenerationMedia, value["asset_id"]).content_sha256 = "0" * 64
    db.commit()
    with pytest.raises(HTTPException) as refused:
        _inspect(db, value)
    assert refused.value.status_code == 403


@pytest.mark.parametrize("failure,reason", [
    (ingest.MediaImportError("webpage", reason="not_playable"), "not_playable"),
    (ingest.MediaImportError("big", reason="too_large"), "too_large"),
    (ingest.MediaImportError("private", reason="source_not_permitted"), "source_not_permitted"),
    (TimeoutError(), "not_playable"),
])
def test_an_address_failing_an_automatic_check_is_quarantined_and_the_exercise_stays(db, monkeypatch, failure, reason):
    def importer(url, **_):
        raise failure

    monkeypatch.setattr(routes, "import_video", importer)
    before = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    body = routes.PreviewRequest(source_url=DOCTOR_URL, exercise_path=PATH, expected_patient_id=1,
                                 expected_edit_count=0, attestation=ATTESTED)
    response = asyncio.run(routes.preview_video(SCOPE["job_id"], body, user=SimpleNamespace(id=7, role="doctor"),
                                                clinic_id=1, db=db))
    assert response.status_code == 422
    import json

    payload = json.loads(response.body)
    _no_raw_address(payload)
    assert (payload["media_status"], payload["quarantine_reason"]) == (DOCTOR_URL_QUARANTINED, reason)
    [row] = db.query(PlanMediaUrlSubmission).all()
    assert (row.status, row.quarantine_reason) == (DOCTOR_URL_QUARANTINED, reason)
    assert db.query(PlanGenerationMedia).count() == 0
    db.expire_all()
    assert db.get(PlanGenerationJob, SCOPE["job_id"]).result_json == before


def test_recorded_source_rights_decide_and_an_attestation_never_overrides_them(db):
    submission = _attempt(db, url=LICENSED_URL)
    assert submission.authority == dmu.RECORDED_SOURCE_PERMISSION
    assert submission.status == DOCTOR_URL_PENDING_VALIDATION


def _approve(db):
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    db.add(RehabPlan(id=1, clinic_id=1, patient_id=1, doctor_id=7, diagnosis="test", diagnosis_hash="test",
                     is_approved=True, status="delivered"))
    phase = job.result_json["phases"][0]
    number = int(phase.get("phase_number") or 1)
    db.add(PlanExercise(plan_id=1, clinic_id=1, phase_number=number, sort_order=number * 100,
                        exercise_name="Quad sets", exercise_id="test_media_001", video_url=None))
    job.plan_id, job.status = 1, "approved"
    db.commit()


def _patient_read(db):
    from app.db.rls_session import reset_current_user, set_current_user

    token = set_current_user(1)
    try:
        return routes.read_content(db, job_id=SCOPE["job_id"], asset_id=_patient_read.asset,
                                   user=SimpleNamespace(id=1, role="patient"), clinic_id=1, range_header="bytes=-8")
    finally:
        reset_current_user(token)


def test_a_video_added_after_approval_needs_the_recorded_media_approval(db, monkeypatch):
    _approve(db)
    submission = _attempt(db)
    value = _preview(db, submission)
    _inspect(db, value)
    before = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    confirmed = _confirm(db, value)
    assert confirmed["media_approval_required"] is True and confirmed["edit_count"] == 0
    db.expire_all()
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    assert job.result_json == before and job.edit_count == 0  # the approved plan is never rewritten
    _patient_read.asset = value["asset_id"]
    with pytest.raises(HTTPException):
        _patient_read(db)  # confirmed, not yet approved for delivery
    released = service.approve_media_delivery(db, asset_id=value["asset_id"], exercise_path=PATH, **SCOPE)
    _no_raw_address(released)
    assert released["media_status"] == DELIVERED and released["replayed"] is False
    assert db.query(PlanExercise).one().video_url.endswith(f"/media/{value['asset_id']}/content")
    [audit] = db.query(AuditLog).filter_by(action="approve_media_delivery").all()
    assert audit.actor_id == 7 and value["asset_id"] in audit.detail
    db.refresh(submission)
    assert submission.status == DELIVERED
    assert _patient_read(db).body == MP4[-8:]
    # A stranger without access to this patient is refused like any absent media.
    from fastapi import HTTPException as Refusal

    def no_access(db, user, patient_id, clinic_id):
        raise Refusal(403, "no access")

    monkeypatch.setattr(routes, "assert_patient_access", no_access)
    with pytest.raises(HTTPException) as stranger:
        _patient_read(db)
    assert stranger.value.status_code == 404
    again = service.approve_media_delivery(db, asset_id=value["asset_id"], exercise_path=PATH, **SCOPE)
    assert again["replayed"] is True and db.query(AuditLog).count() == 1


def test_media_approval_is_refused_for_an_unapproved_plan(db):
    value = _preview(db, _attempt(db))
    _inspect(db, value)
    _confirm(db, value)
    with pytest.raises(service.MediaBindingError):
        service.approve_media_delivery(db, asset_id=value["asset_id"], exercise_path=PATH, **{**SCOPE, "revision": 1})


def test_a_doctor_added_video_is_never_promoted_to_the_library():
    """Plan-scoped: neither the Add Video module nor the media approval writes a library table."""
    for source in (inspect.getsource(dmu), inspect.getsource(service.approve_media_delivery)):
        assert "ExerciseLibrary" not in source and "exercise_media_registration" not in source


def test_submissions_listing_is_client_safe(db):
    _attempt(db, None)
    _preview(db, _attempt(db))
    rows = dmu.submissions_for_exercise(db, exercise_path=PATH, **SCOPE)
    assert [r["status"] for r in rows] == [DOCTOR_URL_PREVIEWABLE, DOCTOR_URL_QUARANTINED]
    _no_raw_address(rows)


def test_a_doctor_address_binds_to_the_exact_exercise_occurrence(db):
    """The confirmation binds to the exercise OCCURRENCE the address was added for (root V5
    identity, domain/exercise_occurrence), not to an array position that can shift."""
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    result = copy.deepcopy(job.result_json)
    result["phases"][0]["exercises"][0]["occurrence_id"] = "ex-original01"
    job.result_json = result
    db.commit()
    submission = _attempt(db)
    assert submission.occurrence_id == "ex-original01"
    assert dmu.submission_view(submission)["occurrence_id"] == "ex-original01"
    value = _preview(db, submission)
    _inspect(db, value)
    dmu.assert_same_occurrence(submission, db.get(PlanGenerationJob, SCOPE["job_id"]).result_json, PATH)
    moved = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    moved["phases"][0]["exercises"][0]["occurrence_id"] = "ex-another0001"
    with pytest.raises(service.MediaBindingError):
        dmu.assert_same_occurrence(submission, moved, PATH)
