"""The registry video under review plays only from its admitted managed object.

Real ORM, the real catalogue clinic principal and the real evaluator; synthetic
grants, object and registry row inside a disposable SQLite schema (test
mechanics only, never a real licence or clinical video).
"""

import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.db.rls_session import reset_current_user, set_current_user
from app.features.plan_generation.domain.source_permissions import PermissionObligations, UsageContext
from app.features.plan_generation.infrastructure.catalogue_media import (
    CatalogueMediaUnavailable,
    review_playback_descriptor,
    review_playback_path,
)
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.source_permission import SourcePermissionGrant, SourcePermissionResource
from tests.fixture_schema import create_tables
from tests.unit.test_catalogue_permissions import catalogue as catalogue_fixture, draft, store  # noqa: F401

catalogue_base = catalogue_fixture
URL = "https://fixture.invalid/registry/synthetic-review.mp4"
URI_SHA = hashlib.sha256(URL.encode()).hexdigest()
SHA = hashlib.sha256(b"synthetic reviewed bytes").hexdigest()


@pytest.fixture
def reviewing(catalogue_base):
    db, repo, _, _ = catalogue_base
    create_tables(db.connection(), ManagedMediaObject, ExerciseLibrary)
    token = set_current_user(1)
    try:
        resource_id = None
        for layer in ("source", "resource"):
            proposal = draft(layer)
            scope = proposal.scope.model_copy(update={"context": UsageContext(clinic_id=1)})
            if layer == "resource":
                scope = scope.model_copy(update={"source_uri_sha256": URI_SHA, "content_sha256": SHA,
                                                 "resource_id": "reviewed-video"})
            proposal = proposal.model_copy(update={
                "scope": scope,
                "obligations": PermissionObligations(allowed_use_scopes=frozenset({"clinic"})),
            })
            row = repo.create_resource(scope.model_copy(update={"context": UsageContext()}), public=True)
            repo.issue(row.id, proposal)
            resource_id = row.id
        db.commit()
    finally:
        reset_current_user(token)
    resource = db.query(SourcePermissionResource).filter_by(id=resource_id).one()
    identity = uuid4()
    descriptor = NativeMediaDescriptor(str(identity), f"objects/{identity.hex}/{SHA}.bin", SHA, 24,
                                       "video/mp4", CHUNK_BYTES, (SHA,))
    obj = ManagedMediaObject.from_descriptor(descriptor, resource, created_by=2)
    row = ExerciseLibrary(exercise_id="REVIEW_SYNTHETIC", canonical_name="Synthetic", specialty="msk",
                          is_active=True, approval_status="approved", video_status="verified",
                          video_url=URL, video_content_sha256=SHA, video_managed_object_id=obj.id)
    db.add_all([obj, row])
    db.commit()
    return db, repo, row, descriptor, resource_id


def test_the_reviewer_streams_only_the_admitted_object_under_current_clinic_rights(reviewing):
    db, _, row, descriptor, _ = reviewing
    assert review_playback_descriptor(db, row=row, clinic_id=1) == descriptor
    assert review_playback_path(row.exercise_id) == "/api/registry/video-reviews/REVIEW_SYNTHETIC/content"
    # Watching records nothing: no usage receipt, no review.
    assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0
    assert row.video_content_review is None


def _refusal(db, row, clinic_id=1):
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        review_playback_descriptor(db, row=row, clinic_id=clinic_id)
    return refused.value.reason


def test_no_admitted_object_is_an_explicit_storage_refusal(reviewing):
    db, _, row, _, _ = reviewing
    row.video_managed_object_id = None
    assert _refusal(db, row) == "storage_unavailable"


@pytest.mark.parametrize("change", ["bytes", "address"])
def test_an_object_that_is_not_the_file_under_review_is_refused(reviewing, change):
    db, _, row, _, _ = reviewing
    if change == "bytes":
        row.video_content_sha256 = "c" * 64
    else:
        row.video_url = "https://fixture.invalid/registry/another.mp4"
    assert _refusal(db, row) == "review_identity_changed"


def test_revoked_rights_stop_review_playback(reviewing):
    db, repo, row, _, resource_id = reviewing
    grant = db.query(SourcePermissionGrant).filter_by(resource_id=resource_id).one()
    token = set_current_user(1)
    try:
        repo.revoke(grant.id, expected_revision=grant.current_revision, reason_reference="synthetic-withdrawal")
        db.commit()
    finally:
        reset_current_user(token)
    assert _refusal(db, row) == "source_authority_unavailable"


def test_a_reviewer_outside_the_clinic_is_an_authority_refusal(reviewing):
    db, _, row, _, _ = reviewing
    db.execute(text("UPDATE doctor_clinic_memberships SET status='suspended' WHERE doctor_user_id=2"))
    assert _refusal(db, row) == "source_authority_unavailable"
