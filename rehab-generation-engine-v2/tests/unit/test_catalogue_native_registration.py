"""Controlled catalogue registration: the only writer of exercise_library.video_managed_object_id.

Before it, nothing linked a registry row to a managed object, so no reviewer
could watch a video under review (playback storage_unavailable) and no worker
could adopt one (STORAGE_UNAVAILABLE): the native path was a dead end.
Real ORM, real catalogue principal and evaluator; synthetic grants and bytes in
a disposable SQLite schema and a temporary file (test mechanics only). The
storage double verifies the digest like NativeMediaStore.stage_local; the real
POSIX store runs on Linux in tests/migrations/test_native_plan_media_pg.py.
"""

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.managed_media_storage import CHUNK_BYTES, MediaStorageError, NativeMediaDescriptor
from app.db.rls_session import reset_current_user, set_current_user
from app.features.plan_generation.infrastructure.catalogue_media import (
    CatalogueMediaUnavailable,
    admit_catalogue_registration,
    register_catalogue_object,
    review_playback_descriptor,
    stage_catalogue_object,
)
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.source_permission import SourcePermissionGrant
from tests.unit.test_catalogue_review_playback import SHA, reviewing as reviewing_fixture
from tests.unit.test_catalogue_permissions import catalogue as catalogue_fixture, store as store_fixture

reviewing = reviewing_fixture
store = store_fixture  # the repository fixture the catalogue fixture builds on
catalogue_base = catalogue_fixture  # requested by the reviewing fixture
BYTES = b"synthetic reviewed bytes"
assert hashlib.sha256(BYTES).hexdigest() == SHA


class Store:
    """stage_local's contract: exact digest and size, or MediaStorageError."""

    def __init__(self, root: Path):
        self.source_root = root
        self.staged = []

    def stage_local(self, source_path, *, expected_sha256, expected_size, content_type):
        data = (self.source_root / source_path).read_bytes()
        if len(data) != expected_size or hashlib.sha256(data).hexdigest() != expected_sha256:
            raise MediaStorageError("Native source byte identity differs")
        identity = uuid4()
        descriptor = NativeMediaDescriptor(str(identity), f"objects/{identity.hex}/{expected_sha256}.bin",
                                           expected_sha256, len(data), content_type, CHUNK_BYTES,
                                           (hashlib.sha256(data).hexdigest(),))
        self.staged.append(descriptor)
        return descriptor


@pytest.fixture
def unlinked(reviewing, tmp_path):
    db, repo, row, _, resource_id = reviewing
    db.query(ManagedMediaObject).delete()
    row.video_managed_object_id = None
    db.commit()
    (tmp_path / "REVIEW").mkdir()
    (tmp_path / "REVIEW" / "synthetic.mp4").write_bytes(BYTES)
    return db, repo, row, Store(tmp_path), resource_id


def _register(db, row, media_store, relative="REVIEW/synthetic.mp4"):
    ticket = admit_catalogue_registration(db, row=row, clinic_id=1)
    db.commit()  # admission ends before filesystem work
    descriptor = stage_catalogue_object(media_store, ticket, relative)
    result = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    db.commit()
    return result, descriptor


def test_registration_links_the_admitted_object_and_unblocks_review_playback(unlinked):
    db, _, row, media_store, _ = unlinked
    with pytest.raises(CatalogueMediaUnavailable) as before:
        review_playback_descriptor(db, row=row, clinic_id=1)
    assert before.value.reason == "storage_unavailable"
    (object_id, created), descriptor = _register(db, row, media_store)
    db.expire_all()
    linked = db.get(ExerciseLibrary, row.id)
    obj = db.get(ManagedMediaObject, object_id)
    assert created and linked.video_managed_object_id == object_id == descriptor.object_id
    assert obj.created_by == 2 and obj.worker_id is None and obj.content_sha256 == SHA
    assert review_playback_descriptor(db, row=linked, clinic_id=1) == descriptor
    # Registration is not a clinical review and records no usage receipt.
    assert linked.video_content_review is None
    assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0


def test_a_registered_row_is_not_registered_twice(unlinked):
    db, _, row, media_store, _ = unlinked
    _register(db, row, media_store)
    db.expire_all()
    with pytest.raises(CatalogueMediaUnavailable) as again:
        admit_catalogue_registration(db, row=db.get(ExerciseLibrary, row.id), clinic_id=1)
    assert again.value.reason == "already_registered"
    assert db.query(ManagedMediaObject).count() == 1


def test_without_a_current_grant_registration_is_refused_and_writes_nothing(unlinked):
    db, repo, row, media_store, resource_id = unlinked
    grant = db.query(SourcePermissionGrant).filter_by(resource_id=resource_id).one()
    token = set_current_user(1)
    try:
        repo.revoke(grant.id, expected_revision=grant.current_revision, reason_reference="synthetic-withdrawal")
        db.commit()
    finally:
        reset_current_user(token)
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        admit_catalogue_registration(db, row=row, clinic_id=1)
    assert refused.value.reason == "source_authority_unavailable"
    assert db.query(ManagedMediaObject).count() == 0 and media_store.staged == []


def test_rights_revoked_between_admission_and_registration_write_nothing(unlinked):
    db, repo, row, media_store, resource_id = unlinked
    ticket = admit_catalogue_registration(db, row=row, clinic_id=1)
    db.commit()
    descriptor = stage_catalogue_object(media_store, ticket, "REVIEW/synthetic.mp4")
    grant = db.query(SourcePermissionGrant).filter_by(resource_id=resource_id).one()
    token = set_current_user(1)
    try:
        repo.revoke(grant.id, expected_revision=grant.current_revision, reason_reference="synthetic-withdrawal")
        db.commit()
    finally:
        reset_current_user(token)
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    db.rollback()
    assert refused.value.reason == "source_authority_unavailable"
    assert db.query(ManagedMediaObject).count() == 0
    assert db.get(ExerciseLibrary, row.id).video_managed_object_id is None


def test_bytes_that_are_not_the_measured_file_are_never_registered(unlinked, tmp_path):
    db, _, row, media_store, _ = unlinked
    (tmp_path / "REVIEW" / "synthetic.mp4").write_bytes(b"different bytes on disk")
    ticket = admit_catalogue_registration(db, row=row, clinic_id=1)
    db.commit()
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        stage_catalogue_object(media_store, ticket, "REVIEW/synthetic.mp4")
    assert refused.value.reason == "storage_unavailable"
    assert db.query(ManagedMediaObject).count() == 0


@pytest.mark.parametrize("relative", ["../escape.mp4", "/abs/synthetic.mp4", "REVIEW/synthetic.avi"])
def test_only_a_server_relative_video_path_is_staged(unlinked, relative):
    db, _, row, media_store, _ = unlinked
    ticket = admit_catalogue_registration(db, row=row, clinic_id=1)
    db.commit()
    with pytest.raises(CatalogueMediaUnavailable):
        stage_catalogue_object(media_store, ticket, relative)
    assert media_store.staged == []


def test_a_row_changed_after_admission_is_not_linked(unlinked):
    db, _, row, media_store, _ = unlinked
    ticket = admit_catalogue_registration(db, row=row, clinic_id=1)
    db.commit()
    descriptor = stage_catalogue_object(media_store, ticket, "REVIEW/synthetic.mp4")
    row.video_content_sha256 = "c" * 64
    db.commit()
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    db.rollback()
    assert refused.value.reason == "review_identity_changed"
    assert db.query(ManagedMediaObject).count() == 0


def test_a_reviewer_outside_the_clinic_cannot_register(unlinked):
    db, _, row, media_store, _ = unlinked
    db.execute(text("UPDATE doctor_clinic_memberships SET status='suspended' WHERE doctor_user_id=2"))
    db.commit()
    with pytest.raises(CatalogueMediaUnavailable) as refused:
        admit_catalogue_registration(db, row=row, clinic_id=1)
    assert refused.value.reason == "source_authority_unavailable"
