"""Real ORM and permission evaluator; synthetic rights, never live adoption proof."""

import importlib.util
from dataclasses import replace
from datetime import timedelta
import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import MetaData, event, text

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.core.registry_media_authority import exercise_content_fingerprint
from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.domain.source_permissions import UsageContext, PermissionObligations
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError, PermissionRevisionConflict, SourcePermissionRepository,
)
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionUsage, SourcePermissionDependency
from tests.unit.test_source_permission_repository import store as store_fixture, draft, NOW
from tests.fixture_schema import copy_tables, sqlite_portable

store = store_fixture
URL = "https://fixture.invalid/synthetic-native.mp4"
URI_SHA = hashlib.sha256(URL.encode()).hexdigest()
PAYLOAD = b"synthetic native object, not a playable clinical video"
SHA = hashlib.sha256(PAYLOAD).hexdigest()
EXERCISE = {"exercise_id":"synthetic-exercise", "name":"Recorded synthetic exercise", "notes":"Recorded instruction"}


@pytest.fixture
def adoption_store(store):
    db, repo = store
    metadata = MetaData()
    metadata.reflect(db.get_bind())
    for model in (ManagedMediaObject, ExerciseLibrary, PlanGenerationMedia):
        # SQLite unit shape only: real PG uses the exact ARRAY definitions.
        sqlite_portable(copy_tables(metadata, model))
    metadata.create_all(db.get_bind())
    row = ExerciseLibrary(
        exercise_id="synthetic-exercise", canonical_name="Recorded synthetic exercise",
        specialty="synthetic", instructions={"en":"Recorded instruction"},
        is_active=True, approval_status="approved", video_status="verified",
        video_url=URL, video_content_sha256=SHA,
    )
    row.video_content_review = dict(status="approved", reviewed_by="existing-reviewer",
        reviewed_at=(NOW-timedelta(days=2)).isoformat(), content_sha256=SHA,
        exercise_fingerprint=exercise_content_fingerprint(row), video_url=URL)
    db.add(row)
    grants = []
    resource_id = None
    for layer in ("source", "resource"):
        proposed = draft(layer)
        if layer == "resource":
            proposed = proposed.model_copy(update={"scope":proposed.scope.model_copy(update={
                "source_uri_sha256":URI_SHA, "content_sha256":SHA})})
        proposed = proposed.model_copy(update={"obligations":PermissionObligations(
            allowed_use_scopes=frozenset({"plan", "case"}))})
        resource = repo.create_resource(proposed.scope, public=True)
        grants.append(repo.issue(resource.id, proposed))
        resource_id = resource.id
    db.execute(text("UPDATE plan_generation_jobs SET status='running',worker_id=:worker,"
                    "attempt_count=2,heartbeat_at=:now WHERE id='job-1'"),
               {"worker":get_worker_id(), "now":NOW})
    db.commit()
    token = set_current_user(None)
    try:
        yield db, repo, resource_id, grants, row
    finally:
        reset_current_user(token)


def prepare(fixture, **changes):
    from app.features.plan_generation.infrastructure.native_media_adoption import prepare_worker_adoption
    values = dict(context=UsageContext(clinic_id=1,patient_id=10,job_id="job-1",plan_revision=0),
        worker_attempt=2, registry_id="synthetic-exercise", exercise_path="phases.0.exercises.0",
        exercise=EXERCISE, resource_id=fixture[2], resource_version="v1",
        expected_size=len(PAYLOAD), content_type="video/mp4", clock=lambda:NOW)
    values.update(changes)
    return prepare_worker_adoption(fixture[0], **values)


def descriptor():
    identity = uuid4()
    return NativeMediaDescriptor(str(identity), f"objects/{identity.hex}/{SHA}.bin", SHA,
                                 len(PAYLOAD), "video/mp4", CHUNK_BYTES, (SHA,))


def adopt(fixture, ticket, native=None, **changes):
    from app.features.plan_generation.infrastructure.native_media_adoption import adopt_worker_media
    return adopt_worker_media(fixture[0], ticket=ticket, descriptor=native or descriptor(),
                              clock=changes.pop("clock", lambda:NOW), **changes)


def assert_no_adoption(db):
    for model in (ManagedMediaObject, PlanGenerationMedia, SourcePermissionUsage, SourcePermissionDependency):
        assert db.query(model).count() == 0


def test_worker_native_adoption_atomic_boundary_is_available():
    # Representation/storage alone cannot atomically associate a real receipt
    # with a plan asset. This is a missing integration contract, not a claim
    # that importing a module proves end-to-end delivery.
    assert importlib.util.find_spec(
        "app.features.plan_generation.infrastructure.native_media_adoption"
    ) is not None, "No transactional native worker adoption boundary exists"


def test_native_worker_receipt_and_asset_are_one_uncommitted_unit(adoption_store):
    db, _, _, _, row = adoption_store
    ticket = prepare(adoption_store)
    db.commit()  # Admission locks end before the separate filesystem stage.
    original_review = dict(row.video_content_review)
    result = adopt(adoption_store, ticket)
    asset = db.query(PlanGenerationMedia).one()
    usage = db.query(SourcePermissionUsage).one()
    assert asset.id == result.asset_id and asset.managed_object_id == result.object_id
    assert asset.registry_content_review == original_review
    # REWRITTEN (root V1, owner media rule 1, 2026-10-11): this line pinned
    # `confirmed_at is None`, i.e. an APPROVED library video adopted by the
    # worker still waited for a per-exercise doctor confirmation. Staging
    # (read-only, 2026-10-11): 959 owner-approved videos and 0 of 24 plan
    # exercises with a video. The owner rule: an approved library video is bound
    # at generation and released by the doctor's plan approval. The binding is
    # final for the generation revision; patient access still requires the
    # approved, delivered plan (content route + recipient RLS), which is the gate.
    assert asset.confirmed_at is not None and asset.confirmed_revision == ticket.request.context.plan_revision
    assert asset.previewed_at is None and asset.content_base64 is None
    assert asset.doctor_id == 2 and asset.patient_id == 10
    assert usage.actor_id is None and usage.worker_id == get_worker_id() and usage.worker_attempt == 2
    assert usage.operation_key == f"media:{asset.id}:preview"
    assert db.query(SourcePermissionDependency).count() == 2
    # SQLite needs an explicit physical transaction before SAVEPOINT to test
    # outer rollback accurately; the fixture begins it in the dedicated test.
    assert db.in_transaction()


def test_failed_asset_flush_rolls_back_receipt_object_and_dependencies(adoption_store):
    db = adoption_store[0]
    ticket = prepare(adoption_store)
    db.commit()
    def fail(mapper, connection, target):
        raise RuntimeError("synthetic asset insert failure")
    event.listen(PlanGenerationMedia, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="synthetic asset"):
            adopt(adoption_store, ticket)
    finally:
        event.remove(PlanGenerationMedia, "before_insert", fail)
    assert_no_adoption(db)


def test_outer_rollback_keeps_no_published_asset_or_receipt(adoption_store):
    db = adoption_store[0]
    ticket = prepare(adoption_store)
    db.commit()
    db.execute(text("BEGIN"))  # Real SQLite transaction, not deferred driver BEGIN.
    adopt(adoption_store, ticket)
    db.rollback()
    assert_no_adoption(db)


def test_replay_rechecks_current_receipt_preserves_expiry_and_avoids_copy(adoption_store):
    db = adoption_store[0]
    ticket = prepare(adoption_store)
    first = adopt(adoption_store, ticket)
    db.commit()
    replay_ticket = prepare(adoption_store)
    assert replay_ticket.reuse_descriptor.object_id == first.object_id
    second = adopt(adoption_store, replay_ticket, replay_ticket.reuse_descriptor)
    assert second.asset_id == first.asset_id and second.expires_at == first.expires_at and second.reused
    assert db.query(SourcePermissionUsage).count() == 1
    assert db.query(ManagedMediaObject).count() == 1


def test_concurrent_ticket_loser_reports_private_unused_object(adoption_store):
    ticket = prepare(adoption_store)
    other_ticket = prepare(adoption_store)
    first = adopt(adoption_store, ticket)
    extra = descriptor()
    second = adopt(adoption_store, other_ticket, extra)
    assert second.asset_id == first.asset_id and second.unused_staged_object_id == extra.object_id
    assert adoption_store[0].query(ManagedMediaObject).count() == 1


@pytest.mark.parametrize("mutation", [
    "UPDATE plan_generation_jobs SET attempt_count=3",
    "UPDATE plan_generation_jobs SET worker_id='lost-worker'",
    "UPDATE plan_generation_jobs SET status='succeeded'",
    "UPDATE plan_generation_jobs SET edit_count=1",
    "UPDATE patients SET source_permission_erased_at=CURRENT_TIMESTAMP",
])
def test_commit_rechecks_actual_claim_and_erasure(adoption_store, mutation):
    db = adoption_store[0]
    ticket = prepare(adoption_store)
    db.execute(text(mutation))
    db.commit()
    with pytest.raises(PermissionAuthorityError):
        adopt(adoption_store, ticket)
    assert_no_adoption(db)


@pytest.mark.parametrize("field,value", [
    ("video_status", "pending_review"), ("approval_status", "pending_review"),
    ("is_active", False), ("video_url", "https://fixture.invalid/replaced.mp4"),
    ("video_content_sha256", "f"*64), ("instructions", {"en":"Changed instruction"}),
    ("video_content_review", None),
])
def test_commit_rechecks_exact_current_recorded_clinical_review(adoption_store, field, value):
    db, _, _, _, row = adoption_store
    ticket = prepare(adoption_store)
    setattr(row, field, value)
    db.commit()
    with pytest.raises((PermissionAuthorityError, PermissionRevisionConflict)):
        adopt(adoption_store, ticket)
    assert_no_adoption(db)


def test_revoked_rights_block_both_new_adoption_and_existing_replay(adoption_store):
    db, repo, _, grants, _ = adoption_store
    ticket = prepare(adoption_store)
    first = adopt(adoption_store, ticket)
    db.commit()
    token = set_current_user(1)
    try:
        repo.revoke(grants[1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
        db.commit()
    finally:
        reset_current_user(token)
    with pytest.raises(PermissionAuthorityError):
        adopt(adoption_store, ticket)
    with pytest.raises(PermissionAuthorityError):
        prepare(adoption_store)
    assert db.query(PlanGenerationMedia).one().id == first.asset_id
    assert db.query(SourcePermissionUsage).count() == 1


def test_expired_admission_never_resets_clock(adoption_store):
    ticket = prepare(adoption_store)
    with pytest.raises(PermissionAuthorityError, match="expired"):
        adopt(adoption_store, ticket, clock=lambda:ticket.expires_at)
    assert_no_adoption(adoption_store[0])


def test_case_native_association_uses_actual_null_patient_and_explicit_case_rights(adoption_store):
    db = adoption_store[0]
    db.execute(text("UPDATE plan_generation_jobs SET patient_id=NULL WHERE id='job-1'"))
    db.commit()
    ticket = prepare(adoption_store, context=UsageContext(clinic_id=1,job_id="job-1",plan_revision=0))
    adopt(adoption_store, ticket)
    assert db.query(PlanGenerationMedia).one().patient_id is None
    usage = db.query(SourcePermissionUsage).one()
    assert usage.patient_id is None and '"use_scope":"case"' in usage.request_snapshot


@pytest.mark.parametrize("changes", [
    {"worker_attempt":None}, {"worker_attempt":1}, {"resource_version":"stale"},
    {"context":UsageContext(clinic_id=2,patient_id=10,job_id="job-1",plan_revision=0)},
    {"exercise":dict(EXERCISE, exercise_id="another-exercise")},
    {"context":UsageContext(clinic_id=1,patient_id=10,job_id="job-1",plan_revision=0,exercise_fingerprint="e"*64)},
])
def test_admission_rejects_missing_or_wrong_identity(adoption_store, changes):
    with pytest.raises((PermissionAuthorityError, ValueError)):
        prepare(adoption_store, **changes)
    assert_no_adoption(adoption_store[0])


def test_wrong_staged_bytes_cannot_create_receipt(adoption_store):
    ticket = prepare(adoption_store)
    native = descriptor()
    native = replace(native, content_size=len(PAYLOAD)+1)
    with pytest.raises(PermissionAuthorityError):
        adopt(adoption_store, ticket, native)
    assert_no_adoption(adoption_store[0])


def test_stage_reuse_never_calls_filesystem_copy(adoption_store):
    from app.features.plan_generation.infrastructure.native_media_adoption import stage_adoption
    ticket = prepare(adoption_store)
    first = adopt(adoption_store, ticket)
    adoption_store[0].commit()
    ticket = prepare(adoption_store)
    class NoCopy:
        def stage_local(self, *args, **kwargs):
            pytest.fail("Existing current native object must not be copied again")
    assert stage_adoption(NoCopy(), ticket, "unused", clock=lambda:NOW).object_id == first.object_id


def test_adoption_rechecks_ticket_deadline_after_receipt_work(adoption_store, monkeypatch):
    ticket = prepare(adoption_store)
    state = [NOW]
    original = SourcePermissionRepository.record_usage
    def delayed(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        state[0] = ticket.expires_at
        return result
    monkeypatch.setattr(SourcePermissionRepository, 'record_usage', delayed)
    with pytest.raises(PermissionAuthorityError, match='expired'):
        adopt(adoption_store, ticket, clock=lambda:state[0])
    assert_no_adoption(adoption_store[0])


def test_replay_rejects_wrong_recorded_job_doctor(adoption_store):
    ticket = prepare(adoption_store)
    adopt(adoption_store, ticket)
    db = adoption_store[0]
    db.query(PlanGenerationMedia).one().doctor_id = 3
    db.commit()
    with pytest.raises((PermissionAuthorityError, PermissionRevisionConflict)):
        prepare(adoption_store)

def test_stage_expiry_reports_private_orphan_instead_of_success(adoption_store):
    from app.features.plan_generation.infrastructure.native_media_adoption import stage_adoption
    ticket = prepare(adoption_store)
    current = [NOW]
    staged = descriptor()
    class DelayedStore:
        def stage_local(self, *args, **kwargs):
            current[0] = ticket.expires_at
            return staged
    with pytest.raises(PermissionAuthorityError) as failure:
        stage_adoption(DelayedStore(), ticket, 'synthetic', clock=lambda:current[0])
    assert failure.value.staged_object_id == staged.object_id

