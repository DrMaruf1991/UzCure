"""ISOLATED-PG probe of the registration-scope defect, written only against the pre-fix API.

Runs unchanged at engine 9b97dd4 (before the fix) and at the fixed HEAD. Synthetic
grants only. Two clinics each hold their OWN clinic-scoped licence for the same
registry video; clinic 1 registers first. Clinic 2 must then be able to register
under its own licence and resolve its own object. Before the fix the global
registry row took clinic 1's clinic-scoped object and clinic 2 was refused
``already_registered``.
"""
import hashlib
import importlib.util
import os
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.features.plan_generation.domain.source_permissions import PermissionObligations
from app.features.plan_generation.infrastructure.catalogue_media import (
    CatalogueMediaUnavailable,
    admit_catalogue_registration,
    register_catalogue_object,
    review_playback_descriptor,
    stage_catalogue_object,
)
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from tests.migrations.test_case_source_permissions_pg import case_pg as case_fixture
from tests.migrations.test_catalogue_permissions_pg import catalogue_pg as catalogue_fixture
from tests.migrations.test_native_media_adoption_pg import BYTES, SHA, native_adoption_pg as native_fixture
from tests.migrations.test_v1197_source_permissions import identity, pg as pg_fixture, proposal

pg = pg_fixture
case_pg = case_fixture
catalogue_pg = catalogue_fixture
native_adoption_pg = native_fixture
URL = "https://fixture.invalid/scope-probe.mp4"


def _install_catalogue_insert_policy(fixture):
    (path,) = (Path(__file__).resolve().parents[2] / "alembic/versions").glob("*_native_catalogue_registration.py")
    spec = importlib.util.spec_from_file_location("scope_probe_catalogue_policy", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with fixture[0][3](runtime=False) as (db, _):
        with Operations.context(MigrationContext.configure(db.connection())):
            migration.upgrade()


def _store(tmp_path):
    from app.core.managed_media_storage import NativeMediaStore

    source, objects = tmp_path / "source", tmp_path / "objects"
    (source / "fixture").mkdir(parents=True)
    objects.mkdir(mode=0o700)
    os.chmod(objects, 0o700)
    (source / "fixture" / "probe.mp4").write_bytes(BYTES)
    return NativeMediaStore(source, objects)


def _two_clinic_licences(fixture):
    uri = hashlib.sha256(URL.encode()).hexdigest()
    with fixture[0][3](runtime=False) as (db, _):
        db.add(ExerciseLibrary(exercise_id="scope-probe", canonical_name="Scope probe exercise",
                               specialty="synthetic", instructions={"en": "Recorded source instruction"},
                               is_active=True, approval_status="approved", video_status="verified",
                               video_url=URL, video_content_sha256=SHA))
        db.execute(DoctorClinicMembership.__table__.insert().values(id=3, doctor_user_id=2, clinic_id=2))
    for clinic in (1, 2):
        with identity(1, clinic), fixture[0][3]() as (_, repo):
            for layer in ("source", "resource"):
                proposed = proposal(layer, clinic)
                scope = proposed.scope.model_dump()
                scope.update(source_id="scope-probe", dataset_id="scope-probe")
                if layer == "resource":
                    scope.update(source_uri_sha256=uri, content_sha256=SHA, resource_id=f"scope-probe-{clinic}")
                proposed = proposed.model_copy(update={
                    "scope": proposed.scope.model_validate(scope),
                    "obligations": PermissionObligations(allowed_use_scopes=frozenset({"plan", "case", "clinic"})),
                })
                resource = repo.create_resource(proposed.scope, public=False)
                repo.issue(resource.id, proposed)


def _register(fixture, store, clinic):
    with identity(2, clinic), fixture[0][3]() as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="scope-probe").one()
        ticket = admit_catalogue_registration(db, row=row, clinic_id=clinic)
        descriptor = stage_catalogue_object(store, ticket, "fixture/probe.mp4")
        object_id, _ = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    return object_id, descriptor


def test_pg_probe_clinic_two_registers_under_its_own_licence_after_clinic_one(native_adoption_pg, tmp_path):
    _install_catalogue_insert_policy(native_adoption_pg)
    _two_clinic_licences(native_adoption_pg)
    store = _store(tmp_path)
    one, _ = _register(native_adoption_pg, store, 1)
    try:
        two, descriptor_two = _register(native_adoption_pg, store, 2)
    except CatalogueMediaUnavailable as refused:
        raise AssertionError(f"clinic 2 blocked by clinic 1's licence: {refused.reason}") from refused
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(ManagedMediaObject.clinic_id).filter_by(id=one).scalar() == 1
        assert db.query(ManagedMediaObject.clinic_id).filter_by(id=two).scalar() == 2
        row = db.query(ExerciseLibrary).filter_by(exercise_id="scope-probe").one()
        db.expunge(row)
    with identity(2, 2), native_adoption_pg[0][3]() as (db, _):
        assert review_playback_descriptor(db, row=row, clinic_id=2) == descriptor_two
