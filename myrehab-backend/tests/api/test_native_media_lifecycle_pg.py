"""The native registry-video positive path, end to end over HTTP on PostgreSQL.

register (catalogue unit of work, current synthetic grant) -> the reviewer
watches the verified managed bytes -> explicit clinical review -> the worker's
final stage admits the object and binds it at generation (owner media rule 1:
no per-exercise doctor confirmation for an approved library video) -> the
patient cannot play it before approval -> approval publishes the managed URL ->
the patient plays it; a stranger and the raw alias never do.

Synthetic grants, review, bytes and actors only (test mechanics; never a real
licence, clinical review or clinical video). Real POSIX native store in a
temporary private directory. The connection is the gate's migrated database;
restricted-role RLS for the same steps is proven in
tests/migrations/test_native_plan_media_pg.py.
"""

# ruff: noqa: F401, F811
# The imported pytest fixtures are discovered by name and injected as arguments.
import copy
import hashlib
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.features.plan_generation.api.test_approval import (
    _disable_rate_limit,
    # Autouse: the clinic/doctor/patient rows the seeded job references. Without it the
    # test passed only when another module had created clinic 1 first (order-dependent).
    _seed_fk_targets,
    _seed_current_job,
    client as approval_client,
    db_session,
)
from tests.features.plan_generation.api.test_confirmed_media import authenticated_fixture

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///") or os.name != "posix",
        reason="Requires dedicated Postgres and a POSIX native store",
    ),
]
BASE = "https://media.uzcure.test/media/exercise-videos"
VIDEO = BASE + "/NATIVE/native-e2e.mp4"
BYTES = b"\x00\x00\x00\x18ftypisom" + b"synthetic-native-e2e" * 40
SHA = hashlib.sha256(BYTES).hexdigest()
REGISTRY_ID = "NATIVE_E2E_001"
PATH = "phases.0.exercises.0"
TEXT = {"en": "Synthetic native movement", "ru": "Синтетическое упражнение",
        "uz": "Sintetik mashq", "uz-Latn": "Sintetik mashq", "uz-Cyrl": "Синтетик машқ"}


@pytest.fixture
def client(approval_client):
    from app.api.deps import get_current_user, require_verified_doctor
    from app.main import app

    previous = dict(app.dependency_overrides)
    doctor = authenticated_fixture(7, "doctor")
    app.dependency_overrides[get_current_user] = doctor
    app.dependency_overrides[require_verified_doctor()] = doctor
    try:
        yield approval_client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.fixture
def native_world(db_session, monkeypatch, tmp_path):
    from app.core.config import get_settings
    from app.core.registry_media_authority import exercise_content_fingerprint
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.exercise_library import ExerciseLibrary

    settings = get_settings()
    source, objects = tmp_path / "source", tmp_path / "objects"
    (source / "NATIVE").mkdir(parents=True)
    objects.mkdir(mode=0o700)
    os.chmod(objects, 0o700)
    (source / "NATIVE" / "native-e2e.mp4").write_bytes(BYTES)
    monkeypatch.setattr(settings, "NATIVE_MEDIA_SOURCE_ROOT", str(source))
    monkeypatch.setattr(settings, "NATIVE_MEDIA_OBJECT_ROOT", str(objects))
    monkeypatch.setattr(settings, "VIDEO_BASE_URL", BASE)
    job_id = _seed_current_job(db_session)
    doctor = db_session.query(Doctor).filter_by(user_id=7).first()
    if doctor is None:
        db_session.add(Doctor(user_id=7, is_verified=True, specialty="rehabilitation"))
    else:
        doctor.is_verified = True
    if not db_session.query(DoctorClinicMembership).filter_by(doctor_user_id=7, clinic_id=1).first():
        db_session.add(DoctorClinicMembership(doctor_user_id=7, clinic_id=1))
    row = ExerciseLibrary(
        exercise_id=REGISTRY_ID, canonical_name=TEXT["en"], display_name=dict(TEXT),
        instructions={key: f"{value}: synthetic instruction." for key, value in TEXT.items()},
        specialty="msk", is_active=True, approval_status="approved", video_status="verified",
        video_url=VIDEO, video_content_sha256=SHA,
    )
    db_session.add(row)
    db_session.commit()
    _grant(db_session)
    return job_id, exercise_content_fingerprint


def _grant(db):
    """Synthetic storage/commercial/redistribution grant for exactly this source and bytes."""
    from app.db.rls_session import reset_current_user, set_current_user
    from app.features.plan_generation.domain.source_permissions import (
        ActionPermission, GrantScope, PermissionAction, PermissionObligations,
    )
    from app.features.plan_generation.infrastructure.media_permissions import canonical_source
    from app.features.plan_generation.infrastructure.source_permission_repo import (
        PermissionDraft, SourcePermissionRepository,
    )
    from app.models.user import User

    if db.get(User, 900) is None:
        db.add(User(id=900, role="admin", is_active=True))
        db.commit()
    _, digest = canonical_source(VIDEO)
    token = set_current_user(900)
    try:
        repo = SourcePermissionRepository(db)
        now = datetime.now(timezone.utc)
        for layer in ("source", "resource"):
            scope = GrantScope(source_id="synthetic-native-e2e", dataset_id="synthetic-fixture", **(
                dict(resource_id="native-e2e", resource_version="1", source_uri_sha256=digest,
                     content_sha256=SHA) if layer == "resource" else {}))
            resource = repo.create_resource(scope, public=True)
            repo.issue(resource.id, PermissionDraft(
                layer=layer, scope=scope, state="approved", valid_from=now - timedelta(days=1),
                expires_at=now + timedelta(days=1),
                permissions=tuple(ActionPermission(action=action, effect="allow") for action in PermissionAction),
                obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan", "case", "clinic"})),
                authority_basis="contract", evidence_reference="synthetic-test-contract",
                evidence_sha256="a" * 64, reason_reference="synthetic-test-review",
            ))
        db.commit()
    finally:
        reset_current_user(token)


def _worker_final_stage(db, job_id):
    """The pipeline's final binding stage as the worker runs it (bind, admit, bind)."""
    from app.db.database import SessionLocal
    from app.db.rls_session import reset_current_user, set_current_user
    from app.features.plan_generation.application.pipeline.registry_binding import bind_media
    from app.features.plan_generation.domain.source_permissions import UsageContext
    from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
    from app.features.plan_generation.infrastructure.native_plan_media import WorkerNativeMediaAdmission
    from app.features.plan_generation.infrastructure.retrieval_permissions import PlanSourceUse
    from app.features.plan_generation.jobs.identity import get_worker_id
    from app.models.exercise_library import ExerciseLibrary
    from app.models.plan_generation_job import PlanGenerationJob

    job = db.get(PlanGenerationJob, job_id)
    authored = copy.deepcopy(job.result_json)
    authored["phases"][0]["exercises"][0]["exercise_id"] = REGISTRY_ID
    registry = {REGISTRY_ID: _row_to_registry(db.query(ExerciseLibrary).filter_by(exercise_id=REGISTRY_ID).one())}
    job.status, job.worker_id, job.attempt_count = "running", get_worker_id(), 2
    job.heartbeat_at = datetime.now(timezone.utc)
    db.commit()
    bound, _, _ = bind_media(authored, registry, "en")
    use = PlanSourceUse(context=UsageContext(clinic_id=1, patient_id=1, job_id=job_id, plan_revision=0),
                        session_factory=SessionLocal, worker_attempt=2)
    token = set_current_user(None)
    try:
        outcome = WorkerNativeMediaAdmission(permission_use=use, storage_configured=True).admit(bound, registry)[PATH]
    finally:
        reset_current_user(token)
    assert "asset_id" in outcome, outcome
    plan, ledger, _ = bind_media(authored, registry, "en", managed_media={PATH: outcome})
    plan["__meta"] = {**authored.get("__meta", {}), "safety": {"media_bindings": ledger}}
    db.expire_all()
    job = db.get(PlanGenerationJob, job_id)
    # The source plan is a manually seeded mechanics fixture. Its clinical
    # fields have now been bound; explicitly supply current synthetic views.
    # This is not translation or clinical-generation acceptance evidence.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    job.result_json, job.status = current_presentations(plan), "succeeded"
    db.commit()
    return outcome


def test_native_registry_video_positive_path_end_to_end(client, db_session, native_world):
    from app.api.deps import get_current_user
    from app.main import app
    from app.models.patient import Patient
    from app.models.plan_exercise import PlanExercise
    from app.models.user import User

    job_id, _ = native_world
    review_base = f"/api/registry/video-reviews/{REGISTRY_ID}"
    # 1. Before registration there is nothing to watch, and never the raw alias.
    item = client.get(review_base).json()
    assert item["playback_url"] is None and item["playback_state"] == "storage_unavailable"
    assert BASE not in str(item)
    # 2. Controlled registration under the current (synthetic) grant.
    registered = client.post(review_base + "/native-object")
    assert registered.status_code == 200, registered.text
    assert registered.json()["status"] == "registered"
    item = registered.json()["item"]
    assert item["playback_state"] == "managed" and item["playback_url"].endswith(review_base + "/content")
    # 3. The reviewer watches the verified managed bytes (full and range).
    assert client.get(review_base + "/content").content == BYTES
    partial = client.get(review_base + "/content", headers={"Range": "bytes=4-11"})
    assert partial.status_code == 206 and partial.content == BYTES[4:12]
    # 4. The explicit clinical review decision (registration recorded none).
    assert item["review_state"] == "pending"
    decided = client.post(review_base + "/decision", json={"decision": "approve", "expected_revision": item["revision"]})
    assert decided.status_code == 200, decided.text
    # 5. The worker's final stage admits the registered object for this plan and binds it at
    #    generation (owner media rule 1, engine V1 dd4ba06): an APPROVED LIBRARY video is
    #    assigned automatically, with no per-exercise doctor confirmation; the plan approval
    #    releases it. (The preview/confirm path stays for a doctor-provided URL, rule 5.)
    outcome = _worker_final_stage(db_session, job_id)
    base = f"/api/plans/jobs/{job_id}"
    read = client.get(base).json()["result"]
    exercise = read["phases"][0]["exercises"][0]
    binding = next(b for b in read["__meta"]["safety"]["media_bindings"] if b["claim_path"] == PATH)
    assert exercise["media_state"] == "available", exercise.get("media_state")
    assert exercise["video_url"] == outcome["url"] and BASE not in str(read)
    assert binding["lifecycle"] == "library_bound" and binding["release"] == "plan_approval"
    content_url = f"{base}/media/{outcome['asset_id']}/content"
    # The doctor watches the bound video in the review before approving.
    assert client.get(content_url).content == BYTES
    # 6. Before the plan approval the patient cannot play it.
    db_session.add(User(id=11, role="patient", is_active=True))
    db_session.get(Patient, 1).user_id = 11
    db_session.commit()
    app.dependency_overrides[get_current_user] = authenticated_fixture(11, "patient")
    assert client.get(content_url).status_code == 404
    assert not [value for (value,) in db_session.query(PlanExercise.video_url).all() if value]
    app.dependency_overrides[get_current_user] = authenticated_fixture(7, "doctor")
    # 7. Approval names the exact current master (no confirmation edit: edit_count stays 0) and
    #    publishes the managed URL, never the catalogue address.
    from app.features.plan_generation.application.presentation_authority import active_contract
    from app.models.plan_generation_job import PlanGenerationJob
    db_session.expire_all()
    current_master_revision = active_contract(db_session.get(PlanGenerationJob, job_id).result_json)[0]["revision"]
    activated = client.post(base + "/approve-activate", json={
        "expected_patient_id": 1, "expected_edit_count": 0, "note": "Reviewed exact demonstration",
        "expected_master_revision": current_master_revision})
    assert activated.status_code == 201, activated.text
    db_session.expire_all()
    published = [value for (value,) in db_session.query(PlanExercise.video_url).all() if value]
    assert any(value.endswith(f"/media/{outcome['asset_id']}/content") for value in published)
    assert not any(BASE in value for value in published)
    # 8. After approval the patient plays it; another patient does not.
    app.dependency_overrides[get_current_user] = authenticated_fixture(11, "patient")
    played = client.get(content_url, headers={"Range": "bytes=-10"})
    assert played.status_code == 206 and played.content == BYTES[-10:]
    app.dependency_overrides[get_current_user] = authenticated_fixture(99, "patient")
    assert client.get(content_url).status_code == 404


def test_registration_without_a_grant_is_refused_and_nothing_plays(client, db_session, native_world):
    from app.db.rls_session import reset_current_user, set_current_user
    from app.features.plan_generation.infrastructure.source_permission_repo import SourcePermissionRepository
    from app.models.source_permission import SourcePermissionGrant

    token = set_current_user(900)
    try:
        repo = SourcePermissionRepository(db_session)
        for grant in db_session.query(SourcePermissionGrant).all():
            repo.revoke(grant.id, expected_revision=grant.current_revision, reason_reference="synthetic withdrawal")
        db_session.commit()
    finally:
        reset_current_user(token)
    review_base = f"/api/registry/video-reviews/{REGISTRY_ID}"
    refused = client.post(review_base + "/native-object")
    assert refused.status_code == 403 and "source_authority_unavailable" in refused.text
    assert client.get(review_base + "/content").status_code == 404
    assert client.get(review_base).json()["playback_url"] is None
