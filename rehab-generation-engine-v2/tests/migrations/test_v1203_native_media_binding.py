"""Actual legacy-to-native representation migration, never playback authority.

SOURCE_PERMISSION_NATIVE_BINDING_BASELINE=1 retains v1107 media representation
for the expected-positive native case RED. Maintenance-only synthetic object
inserts are explicit; no grant, clinical approval or usable gateway is inferred.
"""

from datetime import datetime,timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect,text
from sqlalchemy.exc import DBAPIError

from app.models.managed_media_object import ManagedMediaObject
from tests.migrations.test_v1197_source_permissions import pg as pg_fixture,identity,proposal
from tests.migrations.test_case_source_permissions_pg import ordinary_owner
from tests.migrations.test_v1201_managed_media_objects import metadata

pg = pg_fixture
SOURCE_URL = "https://fixture.invalid/synthetic-video.mp4"
SOURCE_SHA = hashlib.sha256(SOURCE_URL.encode()).hexdigest()


def migration(filename):
    path = Path(__file__).resolve().parents[2]/"alembic/versions"/filename
    spec = importlib.util.spec_from_file_location("binding_test_"+path.stem,path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def binding_migration():
    return migration("v1203_native_media_binding.py")


def insert_media(db, *, object_id=None,case=False,changes=None):
    # This exercises physical representation only. Review JSON is deliberately
    # not a clinical approval; adoption must separately require recorded_review.
    values = dict(
        id=str(uuid4()),job_id="native-case" if case else "job-1",clinic_id=1,doctor_id=2,
        patient_id=None if case else 10,exercise_path="phases.0.exercises.0",
        exercise_fingerprint="e"*64,preview_revision=0,source_url=SOURCE_URL,
        source_url_sha=SOURCE_SHA,preview_token="opaque-synthetic-token",content_type="video/mp4",
        content_sha256="b"*64,content_size=1,content_base64="opaque-synthetic-inline-ciphertext",
        expires_at=datetime.now(timezone.utc),
    )
    if object_id is not None:
        values["content_base64"] = None
        if os.getenv("SOURCE_PERMISSION_NATIVE_BINDING_BASELINE") != "1":
            values.update(storage_kind="native",managed_object_id=object_id,
                          registry_exercise_id="synthetic-exercise",
                          registry_content_review=json.dumps({"synthetic_representation_only":True}))
    values.update(changes or {})
    columns = ",".join(values)
    params = ",".join("CAST(:registry_content_review AS json)" if key=="registry_content_review" else ":"+key
                      for key in values)
    db.execute(text(f"INSERT INTO plan_generation_media ({columns}) VALUES ({params})"),values)
    return values["id"]


@pytest.fixture
def native_binding_pg(pg):
    _,_,role,session = pg
    with session(runtime=False) as (db,_):
        # The historical media table comes from its actual immutable migration,
        # not today's ORM. This makes the before/after representation causal.
        with Operations.context(MigrationContext.configure(db.connection())):
            migration("v1107_confirmed_plan_media.py").upgrade()
            migration("v1201_managed_media_objects.py").upgrade()
        db.execute(text("CREATE TABLE exercise_library(exercise_id varchar(100) PRIMARY KEY,"
                        "video_url text,video_content_sha256 varchar(64),video_content_review json)"))
        db.execute(text("INSERT INTO exercise_library VALUES ('synthetic-exercise',:url,:sha,CAST(:review AS json))"),
                   {"url":SOURCE_URL,"sha":"b"*64,"review":json.dumps({"synthetic_old_record":True})})
        db.execute(text("INSERT INTO plan_generation_jobs(id,doctor_id,patient_id,clinic_id,edit_count,status,attempt_count) "
                        "VALUES ('native-case',2,NULL,1,0,'succeeded',1)"))
        legacy_id = insert_media(db)
        if os.getenv("SOURCE_PERMISSION_NATIVE_BINDING_BASELINE") != "1":
            with Operations.context(MigrationContext.configure(db.connection())):
                binding_migration().upgrade()
        db.execute(text(f"GRANT SELECT,INSERT ON managed_media_objects TO {role}"))
    with identity(1),session() as (_,repo):
        scope = proposal("resource").scope.model_copy(update={"source_uri_sha256":SOURCE_SHA})
        resource = repo.create_resource(scope,public=True)
    with session(runtime=False) as (db,_):
        obj = metadata(resource)
        db.add(obj)
        db.flush()
        object_id = obj.id
    return pg,legacy_id,object_id


def test_pg_native_case_can_be_represented_without_fake_patient_or_inline_bytes(native_binding_pg):
    pg,_,object_id = native_binding_pg
    with pg[3](runtime=False) as (db,_):
        asset_id = insert_media(db,object_id=object_id,case=True)
        assert db.execute(text("SELECT patient_id,content_base64 FROM plan_generation_media WHERE id=:id"),
                          {"id":asset_id}).one() == (None,None)


def test_pg_upgrade_preserves_exact_legacy_inline_and_registry_source(native_binding_pg):
    pg,legacy_id,_ = native_binding_pg
    with pg[3](runtime=False) as (db,_):
        row = db.execute(text("SELECT storage_kind,patient_id,content_base64,source_url,managed_object_id,"
                              "registry_exercise_id,registry_content_review FROM plan_generation_media WHERE id=:id"),
                         {"id":legacy_id}).one()
        assert row == ("encrypted_inline",10,"opaque-synthetic-inline-ciphertext",SOURCE_URL,None,None,None)
        registry = db.execute(text("SELECT video_url,video_content_sha256,video_content_review,video_managed_object_id "
                                   "FROM exercise_library WHERE exercise_id='synthetic-exercise'")).one()
        assert registry == (SOURCE_URL,"b"*64,{"synthetic_old_record":True},None)
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar_one() == 0


@pytest.mark.parametrize("changes", [
    {"content_base64":"fake-inline-copy"}, {"managed_object_id":None}, {"registry_exercise_id":None},
    {"registry_content_review":None}, {"registry_content_review":"null"},
    {"registry_content_review":"[]"}, {"registry_content_review":'"not-a-review-object"'},
    {"storage_kind":"unknown"},
])
def test_pg_native_representation_rejects_mixed_missing_and_json_null_identity(native_binding_pg,changes):
    pg,_,object_id = native_binding_pg
    with pg[3](runtime=False) as (db,_):
        with pytest.raises(DBAPIError) as failure:
            with db.begin_nested():
                insert_media(db,object_id=object_id,case=True,changes=changes)
        assert getattr(failure.value.orig,"pgcode",None) == "23514"


@pytest.mark.parametrize("changes", [
    {"patient_id":None}, {"content_base64":None}, {"registry_content_review":"{}"},
])
def test_pg_legacy_inline_representation_cannot_become_ownerless_or_unbound(native_binding_pg,changes):
    pg,_,_ = native_binding_pg
    with pg[3](runtime=False) as (db,_):
        with pytest.raises(DBAPIError) as failure:
            with db.begin_nested():
                insert_media(db,changes=changes)
        assert getattr(failure.value.orig,"pgcode",None) == "23514"


@pytest.mark.parametrize("changes", [
    {"managed_object_id":"00000000-0000-0000-0000-000000000099"},
    {"registry_exercise_id":"missing-registry-exercise"},
])
def test_pg_native_foreign_keys_require_actual_object_and_registry_row(native_binding_pg,changes):
    pg,_,object_id = native_binding_pg
    with pg[3](runtime=False) as (db,_):
        with pytest.raises(DBAPIError) as failure:
            with db.begin_nested():
                insert_media(db,object_id=object_id,case=True,changes=changes)
        assert getattr(failure.value.orig,"pgcode",None) == "23503"


def own_hidden_tables(db,schema):
    ordinary_owner(db,schema)
    owner = db.execute(text("SELECT current_user")).scalar_one()
    db.execute(text("RESET ROLE"))
    for table in ("exercise_library","plan_generation_media"):
        db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
        db.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        db.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    # Re-upgrade as the real ordinary owner must retain REFERENCES authority.
    db.execute(text(f"GRANT REFERENCES ON managed_media_objects TO {owner}"))
    db.execute(text(f"SET LOCAL ROLE {owner}"))
    return owner


@pytest.mark.parametrize("retained", ["native-case","native-linked","registry-reference"])
def test_pg_downgrade_refuses_hidden_native_history_and_restores_force(native_binding_pg,retained):
    pg,legacy_id,object_id = native_binding_pg
    _,schema,_,session = pg
    with session(runtime=False) as (db,_):
        if retained == "registry-reference":
            db.execute(text("UPDATE exercise_library SET video_managed_object_id=:id"),{"id":object_id})
        else:
            insert_media(db,object_id=object_id,case=retained=="native-case")
        before = db.execute(text("SELECT count(*) FROM plan_generation_media")).scalar_one()
        own_hidden_tables(db,schema)
        assert db.execute(text("SELECT count(*) FROM plan_generation_media")).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM exercise_library")).scalar_one() == 0
        with pytest.raises(RuntimeError,match="preserved"):
            with db.begin_nested():
                with Operations.context(MigrationContext.configure(db.connection())):
                    binding_migration().downgrade()
        forced = db.execute(text("SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class "
                                 "WHERE oid IN ('plan_generation_media'::regclass,'exercise_library'::regclass)")).all()
        assert len(forced)==2 and all(enabled and force for _,enabled,force in forced)
        db.execute(text("RESET ROLE"))
        assert db.execute(text("SELECT count(*) FROM plan_generation_media")).scalar_one() == before
        assert db.execute(text("SELECT content_base64 FROM plan_generation_media WHERE id=:id"),
                          {"id":legacy_id}).scalar_one() == "opaque-synthetic-inline-ciphertext"


def test_pg_legacy_only_downgrade_and_reupgrade_preserve_bytes_as_ordinary_owner(native_binding_pg):
    pg,legacy_id,_ = native_binding_pg
    _,schema,_,session = pg
    with session(runtime=False) as (db,_):
        owner = own_hidden_tables(db,schema)
        with Operations.context(MigrationContext.configure(db.connection())):
            binding_migration().downgrade()
        names = {c["name"] for c in inspect(db.connection()).get_columns("plan_generation_media")}
        assert "storage_kind" not in names and "content_base64" in names
        db.execute(text("RESET ROLE"))
        assert db.execute(text("SELECT content_base64,patient_id FROM plan_generation_media WHERE id=:id"),
                          {"id":legacy_id}).one() == ("opaque-synthetic-inline-ciphertext",10)
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        with Operations.context(MigrationContext.configure(db.connection())):
            binding_migration().upgrade()
        db.execute(text("RESET ROLE"))
        assert db.execute(text("SELECT storage_kind,content_base64 FROM plan_generation_media WHERE id=:id"),
                          {"id":legacy_id}).one() == ("encrypted_inline","opaque-synthetic-inline-ciphertext")
        forced = db.execute(text("SELECT relforcerowsecurity FROM pg_class "
                                 "WHERE oid IN ('plan_generation_media'::regclass,'exercise_library'::regclass)")).scalars().all()
        assert len(forced)==2 and all(forced)


def test_pg_representation_migration_does_not_admit_native_object_reads_or_writes(native_binding_pg):
    pg,_,object_id = native_binding_pg
    with identity(1),pg[3]() as (db,repo):
        repo._admin()
        assert db.query(ManagedMediaObject).filter_by(id=object_id).count() == 0
        assert db.execute(text("SELECT count(*) FROM pg_policies WHERE schemaname=current_schema() "
                              "AND tablename='managed_media_objects'")).scalar_one() == 0
        from app.models.source_permission import SourcePermissionResource
        resource = db.query(SourcePermissionResource).filter_by(source_uri_sha256=SOURCE_SHA).one()
        with pytest.raises(DBAPIError) as failure:
            with db.begin_nested():
                db.add(metadata(resource))
                db.flush()
        assert getattr(failure.value.orig,"pgcode",None) == "42501"
