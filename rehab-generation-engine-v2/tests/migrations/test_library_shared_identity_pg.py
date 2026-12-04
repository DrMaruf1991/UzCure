"""Shared video audit under actual PostgreSQL RLS and catalogue registration."""

from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.registry_media_authority import exercise_content_fingerprint
from app.features.plan_generation.domain.source_permissions import PermissionObligations
from app.features.plan_generation.infrastructure.catalogue_media import (
    admit_catalogue_registration, register_catalogue_object, stage_catalogue_object,
)
from app.features.plan_generation.infrastructure.library_media import record_association, library_media_verification
from app.features.plan_generation.infrastructure.media_permissions import canonical_source
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.media_asset import MediaAsset, ExerciseMediaAssociation
from tests.fixture_schema import create_tables
from tests.migrations.test_library_media_readiness_pg import (
    pg, case_pg, catalogue_pg, native_adoption_pg,  # noqa: F401
)
from tests.migrations.test_native_media_adoption_pg import SHA
from tests.migrations.test_native_plan_media_pg import _install_v1207, _register_as_reviewer, _store
from tests.migrations.test_v1197_source_permissions import identity, proposal


@pytest.fixture
def shared_pg(native_adoption_pg, tmp_path):
    fixture = native_adoption_pg
    _install_v1207(fixture)
    storage = _store(tmp_path)
    first, _, _ = _register_as_reviewer(fixture, storage)
    session = fixture[0][3]
    with session(runtime=False) as (db, _):
        create_tables(db.connection(), MediaAsset, ExerciseMediaAssociation)
        db.execute(text(f"GRANT SELECT ON media_assets, exercise_media_associations TO {fixture[0][2]}"))
        original = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        values = {c.name: getattr(original, c.name) for c in ExerciseLibrary.__table__.columns if not c.primary_key}
        values.update(exercise_id="native-shared-second", canonical_name="Synthetic second exercise",
                      video_url="https://fixture.invalid/second-shared.mp4", video_managed_object_id=None)
        second = ExerciseLibrary(**values)
        second.video_content_review = dict(original.video_content_review,
            video_url=second.video_url, exercise_fingerprint=exercise_content_fingerprint(second))
        db.add(second)
    with identity(1), session() as (_, repo):
        draft = proposal("resource")
        scope = draft.scope.model_copy(update=dict(source_id="native-adoption", dataset_id="native-adoption",
            resource_id="second-shared", source_uri_sha256=canonical_source(values["video_url"])[1], content_sha256=SHA))
        draft = draft.model_copy(update={"scope": scope,
            "obligations": PermissionObligations(allowed_use_scopes=frozenset({"plan", "case", "clinic"}))})
        resource = repo.create_resource(scope, public=True)
        repo.issue(resource.id, draft)
    with identity(2), session() as (db, _):
        second = db.query(ExerciseLibrary).filter_by(exercise_id="native-shared-second").one()
        ticket = admit_catalogue_registration(db, row=second, clinic_id=1)
        descriptor = stage_catalogue_object(storage, ticket, "fixture/synthetic-native-adoption.mp4")
        second_id, created = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
        assert created
    with session(runtime=False) as (db, _):
        for row in db.query(ExerciseLibrary).all():
            record_association(db, row, object_id=row.video_managed_object_id)
        assert db.query(MediaAsset).count() == 1
        assert db.query(ExerciseMediaAssociation).count() == 2
    return fixture, first, second_id


def audit(fixture):
    with identity(2), fixture[0][3]() as (db, _):
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        return library_media_verification(db, principal=(2, 1))


def test_pg_shared_bytes_preserve_two_permission_identities(shared_pg):
    fixture, _, _ = shared_pg
    result = audit(fixture)
    assert result["resolvable"] == result["public_objects"] == 2
    assert result["duplicate_public_objects"] == result["objects_without_association"] == 0
    assert result["unique_public_contents"] == result["shared_public_content_groups"] == 1
    assert all(result[k] == 0 for k in ("unresolvable", "without_approved_association", "invalid_public_objects",
        "duplicate_assets", "duplicate_public_objects", "objects_without_association", "associations_without_object"))


def test_pg_actual_duplicate_and_orphan_still_fail(shared_pg):
    fixture, first, _ = shared_pg
    new_id = uuid4()
    with fixture[0][3](runtime=False) as (db, _):
        original = db.query(ManagedMediaObject).filter_by(id=first).one()
        values = {c.name: getattr(original, c.name) for c in ManagedMediaObject.__table__.columns}
        values.update(id=str(new_id), storage_key=f"objects/{new_id.hex}/{SHA}.bin")
        db.add(ManagedMediaObject(**values))
    result = audit(fixture)
    assert result["duplicate_public_objects"] == result["objects_without_association"] == 1
    assert result["objects_without_association_sample"] == [str(new_id)]


def test_pg_equal_content_source_swap_is_unresolvable(shared_pg):
    fixture, first, second = shared_pg
    with fixture[0][3](runtime=False) as (db, _):
        db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one().video_managed_object_id = second
        db.query(ExerciseLibrary).filter_by(exercise_id="native-shared-second").one().video_managed_object_id = first
    assert audit(fixture)["unresolvable"] == 2


def test_pg_strict_cli_refuses_previous_version_approval(shared_pg, monkeypatch):
    fixture, _, _ = shared_pg
    with fixture[0][3](runtime=False) as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        row.version = int(row.version or 1) + 1
    @contextmanager
    def session_factory():
        engine, schema, role, _ = fixture[0]
        with engine.connect() as connection:
            connection.execute(text(f"SET search_path TO {schema}"))
            connection.execute(text(f"SET ROLE {role}"))
            connection.commit()
            try:
                with Session(bind=connection) as db:
                    yield db
            finally:
                connection.rollback()
                connection.execute(text("RESET ROLE"))
                connection.execute(text("RESET search_path"))
                connection.commit()
    import app.db.database as database
    from app.scripts.library_media import verify
    monkeypatch.setattr(database, "SessionLocal", session_factory)
    assert verify(strict=True, principal=(2, 1)) == 3
