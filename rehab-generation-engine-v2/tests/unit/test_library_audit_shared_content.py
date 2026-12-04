"""Shared bytes do not merge exercise-specific permission identities.

Reproduction: live staging 67a5809 has 959 registered exercise identities,
857 content assets, and wrongly reports 80 duplicate groups / 102 orphans.
Use actual registration and catalogue reads, never fabricated audit answers.
"""

from uuid import uuid4
from contextlib import nullcontext
import pytest

from app.core.registry_media_authority import exercise_content_fingerprint
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.media_asset import ExerciseMediaAssociation, MediaAsset
from app.scripts.provision_staging_video_rights import provision
from tests.unit.test_catalogue_permissions import catalogue, store  # noqa: F401
from tests.unit.test_owner_approved_video_rights import (
    BYTES, STAGING, _bound_media_verification, _register, registry,  # noqa: F401
)


def shared_registration(registry):
    db, storage = registry
    a = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    b = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_B").one()
    b.video_content_sha256 = a.video_content_sha256
    db.query(ExerciseLibrary).filter_by(exercise_id="CLINICIAN").one().is_active = False
    b.video_content_review = dict(b.video_content_review,
        content_sha256=a.video_content_sha256,
        exercise_fingerprint=exercise_content_fingerprint(b))
    (storage.source_root / "OWNER_B" / "OWNER_B.mp4").write_bytes(BYTES["OWNER_A"])
    db.commit()
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    assert _register(db, storage, apply=True).counts() == {"registered": 2}
    assert db.query(MediaAsset).count() == 1
    assert db.query(ExerciseMediaAssociation).count() == 2
    objects = db.query(ManagedMediaObject).all()
    assert len(objects) == 2
    assert len({o.permission_resource_id for o in objects}) == 2
    return db


def test_shared_bytes_distinct_permission_identities_are_not_duplicates_or_orphans(registry):
    db = shared_registration(registry)
    audit = _bound_media_verification(db, (2, 1))
    assert audit["duplicate_public_objects"] == 0
    assert audit["objects_without_association"] == 0
    assert audit["associations_without_object"] == 0


def test_shadowed_public_edge_still_resolves_through_scope_owner(registry):
    from app.features.plan_generation.infrastructure.source_permission_repo import registered_object_id
    from app.models.exercise_media_registration import ExerciseMediaRegistration
    from tests.fixture_schema import create_tables

    db = shared_registration(registry)
    create_tables(db.connection(), ExerciseMediaRegistration)
    anchor = db.query(MediaAsset).one().managed_object_id
    row = db.query(ExerciseLibrary).filter(
        ExerciseLibrary.exercise_id.in_(["OWNER_A", "OWNER_B"]),
        ExerciseLibrary.video_managed_object_id != anchor).one()
    public_id = row.video_managed_object_id
    original = db.get(ManagedMediaObject, public_id)
    values = {c.name: getattr(original, c.name) for c in ManagedMediaObject.__table__.columns}
    own_id = str(uuid4())
    values.update(id=own_id, clinic_id=1, scope_key="clinic:1", storage_key=f"objects/{uuid4().hex}/{original.content_sha256}.bin")
    db.add(ManagedMediaObject(**values))
    db.add(ExerciseMediaRegistration(exercise_id=row.exercise_id, clinic_id=1, managed_object_id=own_id, created_by=2))
    db.flush()
    assert registered_object_id(db, row.exercise_id, 1) == own_id
    assert registered_object_id(db, row.exercise_id, 1, public_only=True) == public_id
    assert registered_object_id(db, row.exercise_id, 2, public_only=True) == public_id
    audit = _bound_media_verification(db, (2, 1))
    assert audit["objects_without_association"] == 0
    # The synthetic clinic object's resource metadata is intentionally incoherent;
    # resolving the real public edge must not make that clinic object valid.
    assert audit["unresolvable"] == 1


def test_public_edge_refuses_a_clinic_scoped_global_pointer(registry):
    from app.features.plan_generation.infrastructure.source_permission_repo import registered_object_id

    db = shared_registration(registry)
    row = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    obj = db.get(ManagedMediaObject, row.video_managed_object_id)
    obj.clinic_id, obj.scope_key = 2, "clinic:2"
    db.flush()
    assert registered_object_id(db, row.exercise_id, 1, public_only=True) is None
    assert registered_object_id(db, row.exercise_id, 2, public_only=True) is None


def test_an_extra_object_of_the_same_permission_identity_is_still_a_duplicate(registry):
    db = shared_registration(registry)
    original = db.query(ManagedMediaObject).first()
    values = {c.name: getattr(original, c.name) for c in ManagedMediaObject.__table__.columns}
    new_id = uuid4()
    values.update(id=str(new_id), storage_key=f"objects/{new_id.hex}/{original.content_sha256}.bin")
    db.add(ManagedMediaObject(**values))
    db.flush()
    audit = _bound_media_verification(db, (2, 1))
    assert audit["duplicate_public_objects"] == 1
    assert audit["objects_without_association"] == 1
    assert audit["objects_without_association_sample"] == [str(new_id)]


def test_removing_one_shared_exercise_association_orphans_only_its_object(registry):
    db = shared_registration(registry)
    canonical = db.query(MediaAsset).one().managed_object_id
    alternate = db.query(ExerciseLibrary).filter(
        ExerciseLibrary.video_managed_object_id != canonical,
        ExerciseLibrary.exercise_id.in_(["OWNER_A", "OWNER_B"])).one()
    db.query(ExerciseMediaAssociation).filter_by(exercise_id=alternate.exercise_id).delete()
    db.flush()
    audit = _bound_media_verification(db, (2, 1))
    assert audit["duplicate_public_objects"] == 0
    assert audit["objects_without_association"] == 1
    assert audit["objects_without_association_sample"] == [alternate.video_managed_object_id]


def test_a_stale_exercise_version_does_not_reach_an_alternate_shared_object(registry):
    db = shared_registration(registry)
    canonical = db.query(MediaAsset).one().managed_object_id
    alternate = db.query(ExerciseLibrary).filter(
        ExerciseLibrary.video_managed_object_id != canonical,
        ExerciseLibrary.exercise_id.in_(["OWNER_A", "OWNER_B"])).one()
    alternate.version = int(alternate.version or 1) + 1
    db.flush()
    audit = _bound_media_verification(db, (2, 1))
    assert audit["objects_without_association"] == 1
    assert audit["objects_without_association_sample"] == [alternate.video_managed_object_id]


def test_strict_audit_rejects_missing_current_association_even_with_shared_asset_anchor(registry, monkeypatch):
    from app.scripts.library_media import verify
    import app.db.database as database

    db = shared_registration(registry)
    canonical = db.query(MediaAsset).one().managed_object_id
    exercise = db.query(ExerciseLibrary).filter_by(video_managed_object_id=canonical).one()
    db.query(ExerciseMediaAssociation).filter_by(exercise_id=exercise.exercise_id).delete()
    db.flush()
    monkeypatch.setattr(database, "SessionLocal", lambda: nullcontext(db))
    # The other association still reaches this shared asset, and both objects
    # resolve, but the canonical exercise lost its required current approval.
    assert verify(strict=True, principal=(2, 1)) == 3


def test_equal_bytes_cannot_hide_a_swapped_exercise_source_registration(registry):
    db = shared_registration(registry)
    a = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    b = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_B").one()
    a.video_managed_object_id, b.video_managed_object_id = b.video_managed_object_id, a.video_managed_object_id
    db.flush()
    audit = _bound_media_verification(db, (2, 1))
    assert audit["unresolvable"] == 2


def test_one_valid_reference_does_not_validate_another_exercises_same_hash_reference(registry):
    db = shared_registration(registry)
    a = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    b = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_B").one()
    b.video_managed_object_id = a.video_managed_object_id
    db.flush()
    assert _bound_media_verification(db, (2, 1))["unresolvable"] == 1


@pytest.mark.parametrize("field,value", [
    ("resource_version", "another-version"),
    ("source_uri_sha256", "f" * 64),
    ("content_sha256", "f" * 64),
])
def test_object_resource_metadata_mismatch_remains_visible_and_fails(registry, field, value):
    db = shared_registration(registry)
    obj = db.query(ManagedMediaObject).first()
    setattr(obj, field, value)
    db.flush()
    audit = _bound_media_verification(db, (2, 1))
    assert audit["invalid_public_objects"] == 1
    assert audit["unresolvable"] == 1
