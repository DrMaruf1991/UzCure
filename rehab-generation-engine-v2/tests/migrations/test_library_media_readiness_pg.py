"""ROOT V5: the library readiness reads registered objects as a principal the RLS policy admits.

Staging clone of live (2026-10-12, engine ed6c99a): registration wrote 959 public
managed objects, linked all 959 reviewed registry rows, sha256 matching in all 959
(superuser counts). ``library_media --check/--verify`` and the health payload read
as the restricted runtime role with ``app.bypass_rls=on``; the managed_media_objects
read policy (native_identity_read) admits a consumer, catalogue or recipient
principal and no bypass, so that reader saw 0 objects: readiness 0 of 959
resolvable, and the duplicate/orphan audit counted over an empty set.

Real PostgreSQL, the real restricted role, the actual frozen policies, a real
catalogue registration. Synthetic grants and bytes only.
"""

from sqlalchemy import text

from app.features.plan_generation.infrastructure.library_media import (
    library_media_readiness,
    library_media_verification,
)
from app.models.managed_media_object import ManagedMediaObject
from app.models.media_asset import ExerciseMediaAssociation, MediaAsset
from tests.fixture_schema import create_tables
from tests.migrations.test_case_source_permissions_pg import case_pg as case_fixture
from tests.migrations.test_catalogue_permissions_pg import catalogue_pg as catalogue_fixture
from tests.migrations.test_native_media_adoption_pg import native_adoption_pg as native_fixture
from tests.migrations.test_native_plan_media_pg import _install_v1207, _register_as_reviewer, _store
from tests.migrations.test_v1197_source_permissions import identity, pg as pg_fixture

pg = pg_fixture
case_pg = case_fixture
catalogue_pg = catalogue_fixture
native_adoption_pg = native_fixture

def test_pg_registered_library_video_is_resolvable_to_the_readiness_reader(native_adoption_pg, tmp_path):
    _install_v1207(native_adoption_pg)
    object_id, created, _ = _register_as_reviewer(native_adoption_pg, _store(tmp_path))
    assert created
    _, _, role, session = native_adoption_pg[0]
    with session(runtime=False) as (db, _):
        create_tables(db.connection(), MediaAsset, ExerciseMediaAssociation)
        db.execute(text(f"GRANT SELECT ON media_assets, exercise_media_associations TO {role}"))
        # Superuser truth: one public object, linked, same bytes.
        obj = db.query(ManagedMediaObject).filter_by(id=object_id).one()
        assert obj.clinic_id is None
    with identity(2, 1), session() as (db, _):
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        # The trap, measured: the bypass reader sees no managed object at all.
        assert db.query(ManagedMediaObject).count() == 0
        unmeasured = library_media_readiness(db, principal=None, alert=False)
        measured = library_media_readiness(db, principal=(2, 1), alert=False)
        audit = library_media_verification(db, principal=(2, 1))
    # Without a principal nothing about objects is claimed (never "0 resolvable").
    assert (unmeasured["state"], unmeasured["resolvable"]) == ("UNMEASURED", None)
    # As the verified catalogue principal (the registrant), the registered video resolves.
    assert (measured["state"], measured["reviewed_offerable"], measured["resolvable"]) == ("CONSISTENT", 1, 1)
    assert (audit["public_objects"], audit["duplicate_public_objects"]) == (1, 0)

def test_pg_another_clinics_unverified_actor_cannot_measure_through_the_principal(native_adoption_pg, tmp_path):
    _install_v1207(native_adoption_pg)
    _register_as_reviewer(native_adoption_pg, _store(tmp_path))
    _, _, role, session = native_adoption_pg[0]
    with session(runtime=False) as (db, _):
        create_tables(db.connection(), MediaAsset, ExerciseMediaAssociation)
        db.execute(text(f"GRANT SELECT ON media_assets, exercise_media_associations TO {role}"))
    with identity(1, 1), session() as (db, _):
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        # User 1 is the platform administrator in this fixture, not a verified clinic doctor.
        refused = library_media_readiness(db, principal=(1, 1), alert=False)
    assert (refused["state"], refused["reason"]) == ("UNMEASURED", "library_media_principal_refused")
