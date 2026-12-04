"""A clinic's licence decides only that clinic's registration of a registry video.

Auditor finding (2026-10-08, work/claude-audit/engine-native/tests/unit/
test_claude_audit_registration_scope.py): ``exercise_library`` is one GLOBAL row,
but registration linked its single ``video_managed_object_id`` to an object that
took the licensed resource's clinic. A clinic-1-scoped licence linked the global
row to a clinic-1 object; clinic 2 was then ``already_registered`` forever while
every reader refused it (object clinic not in (None, 2)).

Real ORM, real catalogue principal and evaluator; synthetic grants and bytes in a
disposable SQLite schema (test mechanics only, never a real licence).
"""

import pytest
from sqlalchemy import text

from app.db.rls_session import reset_current_clinic, reset_current_user, set_current_clinic, set_current_user
from app.features.plan_generation.domain.source_permissions import PermissionObligations, UsageContext
from app.features.plan_generation.infrastructure.catalogue_media import (
    CatalogueMediaUnavailable,
    admit_catalogue_registration,
    register_catalogue_object,
    review_playback_descriptor,
    stage_catalogue_object,
)
from app.models.exercise_library import ExerciseLibrary
from app.models.exercise_media_registration import ExerciseMediaRegistration
from app.models.managed_media_object import ManagedMediaObject
from app.models.source_permission import SourcePermissionResource
from tests.fixture_schema import create_tables
from tests.unit.test_catalogue_native_registration import (  # noqa: F401
    catalogue_base, reviewing, store, unlinked,
)
from tests.unit.test_catalogue_review_playback import SHA, URI_SHA
from tests.unit.test_source_permission_repository import draft


@pytest.fixture
def clinics(unlinked):
    """Doctor 2 is an active verified member of clinics 1 and 2; nothing is registered."""
    db, repo, row, media_store, resource_id = unlinked
    create_tables(db.connection(), ExerciseMediaRegistration)
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    db.execute(DoctorClinicMembership.__table__.insert().values(doctor_user_id=2, clinic_id=2))
    db.commit()
    return db, repo, row, media_store, resource_id


def _scope_existing_to_clinic_one(db, resource_id):
    db.execute(text("UPDATE source_permission_resources SET clinic_id=1, scope_key='clinic:1' WHERE id=:i"),
               {"i": resource_id})
    db.commit()


def _licence(db, repo, clinic, *, public):
    """Synthetic source + resource grants for ``clinic`` (test fixture, never a real licence)."""
    token = set_current_user(1)
    try:
        for layer in ("source", "resource"):
            proposal = draft(layer)
            scope = proposal.scope.model_copy(update={"context": UsageContext(clinic_id=clinic)})
            if layer == "resource":
                scope = scope.model_copy(update={"source_uri_sha256": URI_SHA, "content_sha256": SHA,
                                                 "resource_id": f"reviewed-video-clinic-{clinic}"})
            proposal = proposal.model_copy(update={
                "scope": scope,
                "obligations": PermissionObligations(allowed_use_scopes=frozenset({"clinic"})),
            })
            owner = scope.model_copy(update={"context": UsageContext() if public else UsageContext(clinic_id=clinic)})
            created = repo.create_resource(owner, public=public)
            repo.issue(created.id, proposal)
        db.commit()
    finally:
        reset_current_user(token)


def _grant_existing_public_resource_to(db, repo, resource_id, clinic):
    """A second clinic's synthetic grant on the SAME public resource (shared public licence)."""
    token = set_current_user(1)
    try:
        resource = db.get(SourcePermissionResource, resource_id)
        sources = db.query(SourcePermissionResource).filter(
            SourcePermissionResource.source_uri_sha256.is_(None),
            SourcePermissionResource.clinic_id.is_(None),
        ).all()
        for layer, target in (("source", sources[-1]), ("resource", resource)):
            proposal = draft(layer)
            scope = proposal.scope.model_copy(update={"context": UsageContext(clinic_id=clinic)})
            if layer == "resource":
                scope = scope.model_copy(update={"source_uri_sha256": URI_SHA, "content_sha256": SHA,
                                                 "resource_id": resource.resource_id})
            repo.issue(target.id, proposal.model_copy(update={
                "scope": scope,
                "obligations": PermissionObligations(allowed_use_scopes=frozenset({"clinic"})),
            }))
        db.commit()
    finally:
        reset_current_user(token)


def _as_clinic(clinic):
    return set_current_clinic(clinic)


def _register(db, row, media_store, clinic):
    token = _as_clinic(clinic)
    try:
        ticket = admit_catalogue_registration(db, row=row, clinic_id=clinic)
        db.commit()
        descriptor = stage_catalogue_object(media_store, ticket, "REVIEW/synthetic.mp4")
        object_id, created = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
        db.commit()
        return object_id, created, descriptor
    finally:
        reset_current_clinic(token)


def _playback(db, row, clinic):
    token = _as_clinic(clinic)
    try:
        return review_playback_descriptor(db, row=row, clinic_id=clinic)
    finally:
        reset_current_clinic(token)


def _admit(db, row, clinic):
    token = _as_clinic(clinic)
    try:
        return admit_catalogue_registration(db, row=row, clinic_id=clinic)
    finally:
        reset_current_clinic(token)


def _row(db, row):
    db.expire_all()
    return db.get(ExerciseLibrary, row.id)


def test_each_clinic_registers_under_its_own_licence_and_resolves_only_its_own(clinics):
    db, repo, row, media_store, resource_id = clinics
    _scope_existing_to_clinic_one(db, resource_id)
    _licence(db, repo, 2, public=False)

    one, created_one, descriptor_one = _register(db, row, media_store, 1)
    # Clinic 1's clinic-scoped object never becomes the global row's object.
    assert created_one and _row(db, row).video_managed_object_id is None
    two, created_two, descriptor_two = _register(db, _row(db, row), media_store, 2)
    assert created_two and one != two

    assert db.get(ManagedMediaObject, one).clinic_id == 1
    assert db.get(ManagedMediaObject, two).clinic_id == 2
    registrations = {(r.clinic_id, r.managed_object_id) for r in db.query(ExerciseMediaRegistration)}
    assert registrations == {(1, one), (2, two)}
    linked = _row(db, row)
    assert linked.video_managed_object_id is None
    assert _playback(db, linked, 1) == descriptor_one
    assert _playback(db, linked, 2) == descriptor_two


def test_clinic_two_is_never_blocked_by_clinic_one(clinics):
    """Auditor RED: clinic 2 was ``already_registered`` after clinic 1's scoped registration."""
    db, _, row, media_store, resource_id = clinics
    _scope_existing_to_clinic_one(db, resource_id)
    _register(db, row, media_store, 1)
    linked = _row(db, row)
    with pytest.raises(CatalogueMediaUnavailable) as admitted:
        _admit(db, linked, 2)
    # Clinic 2 has no licence of its own: the exact refusal is authority, not "already registered".
    assert admitted.value.reason == "source_authority_unavailable"
    with pytest.raises(CatalogueMediaUnavailable) as played:
        _playback(db, linked, 2)
    assert played.value.reason == "storage_unavailable"


def test_a_public_licence_is_shared(clinics):
    db, repo, row, media_store, resource_id = clinics
    _grant_existing_public_resource_to(db, repo, resource_id, 2)
    object_id, created, descriptor = _register(db, row, media_store, 1)
    linked = _row(db, row)
    assert created and db.get(ManagedMediaObject, object_id).clinic_id is None
    assert linked.video_managed_object_id == object_id
    assert db.query(ExerciseMediaRegistration).count() == 0
    # Clinic 2 resolves the same public object; registering it again is "already registered".
    assert _playback(db, linked, 2) == descriptor
    with pytest.raises(CatalogueMediaUnavailable) as again:
        _admit(db, linked, 2)
    assert again.value.reason == "already_registered"


def test_a_clinics_own_object_is_resolved_before_the_public_one(clinics):
    db, repo, row, media_store, resource_id = clinics
    _scope_existing_to_clinic_one(db, resource_id)
    own, _, own_descriptor = _register(db, row, media_store, 1)
    _licence(db, repo, 2, public=True)
    public, _, public_descriptor = _register(db, _row(db, row), media_store, 2)
    linked = _row(db, row)
    assert db.get(ManagedMediaObject, public).clinic_id is None
    assert linked.video_managed_object_id == public
    assert _playback(db, linked, 1) == own_descriptor
    assert _playback(db, linked, 2) == public_descriptor


def test_unlicensed_registration_is_refused_and_writes_nothing(clinics):
    db, _, row, media_store, resource_id = clinics
    _scope_existing_to_clinic_one(db, resource_id)
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        _admit(db, row, 2)
    assert refused.value.reason == "source_authority_unavailable"
    assert db.query(ManagedMediaObject).count() == 0
    assert db.query(ExerciseMediaRegistration).count() == 0
    assert _row(db, row).video_managed_object_id is None and media_store.staged == []


def test_a_public_object_is_never_recorded_as_a_clinic_registration(clinics):
    from app.features.plan_generation.infrastructure.catalogue_permissions import CatalogueSourcePermissions
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError

    db, _, row, media_store, _ = clinics
    object_id, _, _ = _register(db, row, media_store, 1)
    with pytest.raises(PermissionAuthorityError):
        CatalogueSourcePermissions(db).record_clinic_registration(
            row.exercise_id, db.get(ManagedMediaObject, object_id), clinic_id=1)
    assert db.query(ExerciseMediaRegistration).count() == 0
