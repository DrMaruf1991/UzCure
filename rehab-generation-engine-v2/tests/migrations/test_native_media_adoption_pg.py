"""Actual restricted-role native adoption. Synthetic authority, no live grants.

SOURCE_PERMISSION_NATIVE_ADOPTION_BASELINE=1 retains v1201 default-deny object
policies for the expected-positive RED. Default installs actual parent v1204.
No native policy is installed by the test itself; no clinical gateway claim.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.core.registry_media_authority import exercise_content_fingerprint
from app.features.plan_generation.domain.source_permissions import UsageContext, PermissionObligations
from app.features.plan_generation.infrastructure.catalogue_permissions import CatalogueSourcePermissions
from app.features.plan_generation.infrastructure.native_media_adoption import prepare_worker_adoption, adopt_worker_media
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionUsage
from tests.migrations.test_catalogue_permissions_pg import catalogue_pg as catalogue_fixture
from tests.migrations.test_case_source_permissions_pg import case_pg as case_fixture
from tests.migrations.test_v1197_source_permissions import pg as pg_fixture, identity, proposal

pg = pg_fixture
case_pg = case_fixture
catalogue_pg = catalogue_fixture
URL = "https://fixture.invalid/synthetic-native-adoption.mp4"
URI_SHA = hashlib.sha256(URL.encode()).hexdigest()
BYTES = b"synthetic storage bytes, no clinical video"
SHA = hashlib.sha256(BYTES).hexdigest()
EXERCISE = {"exercise_id":"native-synthetic", "name":"Synthetic recorded exercise", "notes":"Recorded source instruction"}


def descriptor():
    key = uuid4()
    return NativeMediaDescriptor(str(key),f"objects/{key.hex}/{SHA}.bin",SHA,len(BYTES),
                                 "video/mp4",CHUNK_BYTES,(SHA,))


@pytest.fixture
def native_adoption_pg(catalogue_pg):
    _,schema,role,session = catalogue_pg
    with session(runtime=False) as (db,_):
        row = ExerciseLibrary(exercise_id="native-synthetic",canonical_name="Synthetic recorded exercise",
            specialty="synthetic",instructions={"en":"Recorded source instruction"},
            is_active=True,approval_status="approved",video_status="verified",video_url=URL,
            video_content_sha256=SHA)
        row.video_content_review = dict(status="approved",reviewed_by="synthetic-recorded-reviewer",
            reviewed_at=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),video_url=URL,
            content_sha256=SHA,exercise_fingerprint=exercise_content_fingerprint(row))
        db.add(row)
        db.flush()
        db.execute(text("UPDATE plan_generation_jobs SET status='running',worker_id=:worker,"
                        "attempt_count=2,heartbeat_at=clock_timestamp() WHERE id IN ('job-1','case-1')"),
                   {"worker":get_worker_id()})
        # ACL is necessary but not sufficient: actual FORCE RLS must authorize
        # each insert, and the baseline deliberately has no object policies.
        db.execute(text(f"GRANT SELECT,INSERT ON managed_media_objects,plan_generation_media TO {role}"))
        # SELECT FOR UPDATE needs UPDATE ACL, although adoption never edits the
        # registry. Actual preview_api has both privileges; catalogue_pg creates
        # this table after the base broad grant and grants only SELECT.
        db.execute(text(f"GRANT UPDATE ON exercise_library TO {role}"))
        if os.getenv("SOURCE_PERMISSION_NATIVE_ADOPTION_BASELINE") != "1":
            paths = list((Path(__file__).resolve().parents[2]/"alembic/versions").glob("v1204*.py"))
            assert len(paths)==1, "One explicit native admission policy migration required"
            spec = importlib.util.spec_from_file_location("native_adoption_policy_test",paths[0])
            migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration)
            with Operations.context(MigrationContext.configure(db.connection())):
                migration.upgrade()
        # Per-clinic registrations (v1208): every native reader resolves through
        # them, under their real FORCE RLS policies (frozen v1208 SQL), never a
        # policy-less copy.
        from app.models.exercise_media_registration import ExerciseMediaRegistration
        from tests.fixture_schema import create_tables

        create_tables(db.connection(), ExerciseMediaRegistration)
        frozen = Path(__file__).resolve().parents[2]/"alembic/frozen/media_registration_20261008.py"
        spec = importlib.util.spec_from_file_location("media_registration_policy_test",frozen)
        policies = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(policies)
        for statement in policies.registration_policy_sql():
            db.execute(text(statement))
        # As the deploy's default privileges do (tables AND their sequences).
        db.execute(text(f"GRANT SELECT,INSERT ON exercise_media_registrations TO {role}"))
        db.execute(text(f"GRANT USAGE ON SEQUENCE exercise_media_registrations_id_seq TO {role}"))
    grants = []
    resource_id = None
    with identity(1),session() as (_,repo):
        for layer in ("source","resource"):
            proposed = proposal(layer)
            scope = proposed.scope.model_dump()
            scope.update(source_id="native-adoption",dataset_id="native-adoption")
            if layer=="resource":
                scope.update(source_uri_sha256=URI_SHA,content_sha256=SHA)
            proposed = proposed.model_copy(update={
                "scope":proposed.scope.model_validate(scope),
                "obligations":PermissionObligations(allowed_use_scopes=frozenset({"plan","case","clinic"})),
            })
            resource = repo.create_resource(proposed.scope,public=True)
            resource_id = resource.id
            grants.append(repo.issue(resource.id,proposed))
    return catalogue_pg,resource_id,grants


def prepare(fixture, db, *, case=False):
    return prepare_worker_adoption(db,context=UsageContext(clinic_id=1,patient_id=None if case else 10,
        job_id="case-1" if case else "job-1",plan_revision=0),worker_attempt=2,
        registry_id="native-synthetic",exercise_path="phases.0.exercises.1",exercise=EXERCISE,
        resource_id=fixture[1],resource_version="1",expected_size=len(BYTES),content_type="video/mp4")


def admitted(fixture, *, case=False):
    with identity(None),fixture[0][3]() as (db,_):
        return prepare(fixture,db,case=case)


def registered(fixture, *, case=False):
    ticket = admitted(fixture,case=case)
    with identity(None),fixture[0][3]() as (db,_):
        result = adopt_worker_media(db,ticket=ticket,descriptor=descriptor())
    return ticket,result


def new_counts(fixture):
    with fixture[0][3](runtime=False) as (db,_):
        return tuple(db.execute(text(sql)).scalar_one() for sql in (
            "SELECT count(*) FROM managed_media_objects",
            "SELECT count(*) FROM plan_generation_media WHERE storage_kind='native'",
            "SELECT count(*) FROM source_permission_usage WHERE operation_key LIKE 'media:%' AND "
            "operation_key<>'media:12345678-1234-1234-1234-123456789012:preview'",
        ))


@pytest.mark.parametrize("case",[False,True],ids=["linked","unlinked-case"])
def test_pg_real_worker_atomically_registers_native_without_doctor_impersonation(native_adoption_pg,case):
    ticket,result = registered(native_adoption_pg,case=case)
    with native_adoption_pg[0][3](runtime=False) as (db,_):
        asset = db.query(PlanGenerationMedia).filter_by(id=result.asset_id).one()
        receipt = db.query(SourcePermissionUsage).filter_by(operation_key=f"media:{result.asset_id}:preview").one()
        assert asset.managed_object_id==result.object_id and asset.content_base64 is None
        assert asset.patient_id==(None if case else 10) and asset.doctor_id==2
        assert receipt.actor_id is None and receipt.worker_id==get_worker_id() and receipt.worker_attempt==2
        # OWNER MEDIA RULE 1 (V1, dd4ba06): an APPROVED library video is bound at generation, with no
        # per-exercise doctor confirmation. The binding is final (confirmed_at set by the worker) and
        # attributed to no person; the patient still reads it only through an approved, delivered plan (RLS).
        assert asset.confirmed_at is not None and asset.registry_content_review["reviewed_by"]=="synthetic-recorded-reviewer"
        assert asset.expires_at==ticket.expires_at
        assert db.execute(text("SELECT count(*) FROM source_permission_dependencies WHERE usage_id=:id"),
                          {"id":receipt.id}).scalar_one()==2
    assert new_counts(native_adoption_pg)==(1,1,1)


def test_pg_native_receipt_object_and_binding_all_rollback_on_asset_failure(native_adoption_pg):
    ticket = admitted(native_adoption_pg)
    def reject(mapper,connection,target):
        if target.storage_kind=="native":
            raise RuntimeError("synthetic native association failure")
    event.listen(PlanGenerationMedia,"before_insert",reject)
    try:
        with identity(None),native_adoption_pg[0][3]() as (db,_):
            with pytest.raises(RuntimeError,match="association failure"):
                adopt_worker_media(db,ticket=ticket,descriptor=descriptor())
    finally:
        event.remove(PlanGenerationMedia,"before_insert",reject)
    assert new_counts(native_adoption_pg)==(0,0,0)


def test_pg_replay_rechecks_actual_receipt_and_keeps_original_deadline(native_adoption_pg):
    ticket,first = registered(native_adoption_pg)
    with identity(None),native_adoption_pg[0][3]() as (db,_):
        replay = prepare(native_adoption_pg,db)
        second = adopt_worker_media(db,ticket=replay,descriptor=replay.reuse_descriptor)
        assert second.asset_id==first.asset_id and second.expires_at==first.expires_at and second.reused
    assert new_counts(native_adoption_pg)==(1,1,1)


def test_pg_revocation_after_admission_blocks_before_native_insert(native_adoption_pg):
    ticket = admitted(native_adoption_pg)
    with identity(1),native_adoption_pg[0][3]() as (_,repo):
        repo.revoke(native_adoption_pg[2][-1].grant_id,expected_revision=1,reason_reference="synthetic withdrawal")
    with identity(None),native_adoption_pg[0][3]() as (db,_),pytest.raises(PermissionAuthorityError):
        adopt_worker_media(db,ticket=ticket,descriptor=descriptor())
    assert new_counts(native_adoption_pg)==(0,0,0)


@pytest.mark.parametrize("mutation",[
    "UPDATE plan_generation_jobs SET attempt_count=3 WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET heartbeat_at=clock_timestamp()-interval '41 seconds' WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET edit_count=1 WHERE id='job-1'",
    "UPDATE patients SET source_permission_erased_at=clock_timestamp() WHERE id=10",
    "UPDATE exercise_library SET video_status='pending_review' WHERE exercise_id='native-synthetic'",
])
def test_pg_claim_review_revision_and_erasure_rechecked_at_commit(native_adoption_pg,mutation):
    ticket = admitted(native_adoption_pg)
    with native_adoption_pg[0][3](runtime=False) as (db,_):
        db.execute(text(mutation))
    with identity(None),native_adoption_pg[0][3]() as (db,_),pytest.raises(PermissionAuthorityError):
        adopt_worker_media(db,ticket=ticket,descriptor=descriptor())
    assert new_counts(native_adoption_pg)==(0,0,0)


@pytest.mark.parametrize("actor",[None,1,2,3,9])
def test_pg_native_metadata_default_denies_generic_actor_or_bypass(native_adoption_pg,actor):
    registered(native_adoption_pg)
    with identity(actor),native_adoption_pg[0][3]() as (db,repo):
        repo._setting("app.source_permission_actor",actor if actor is not None else "")
        repo._setting("app.source_permission_clinic",1)
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        assert db.query(ManagedMediaObject).count()==0


def test_pg_actual_catalogue_member_reads_metadata_but_cannot_insert(native_adoption_pg):
    _,result = registered(native_adoption_pg)
    with identity(2),native_adoption_pg[0][3]() as (db,_):
        with CatalogueSourcePermissions(db)._principal(1):
            assert db.query(ManagedMediaObject.id).all()==[(result.object_id,)]
            with pytest.raises(DBAPIError) as failure:
                with db.begin_nested():
                    db.execute(text("INSERT INTO managed_media_objects SELECT * FROM managed_media_objects"))
            assert getattr(failure.value.orig,"pgcode",None)=="42501"


@pytest.mark.parametrize("changes",[
    {"worker":"forged-worker"},{"attempt":"99"},{"actor":"1"},{"clinic":"2"},
    {"job":"missing-job"},
])
def test_pg_forged_incomplete_claim_markers_cannot_read_native(native_adoption_pg,changes):
    registered(native_adoption_pg)
    with identity(None),native_adoption_pg[0][3]() as (db,repo):
        values=dict(actor=None,clinic=1,job="job-1",worker=get_worker_id(),attempt=2)
        values.update(changes)
        for key,value in values.items():
            repo._setting("app.source_permission_"+key,value if value is not None else "")
        assert db.query(ManagedMediaObject).count()==0


def test_pg_recipient_read_is_exact_published_object_not_all_public_objects(native_adoption_pg):
    ticket,result = registered(native_adoption_pg)
    # Another real case worker produces an independently authorized public
    # source object. The patient's read principal must not reveal it.
    _,other = registered(native_adoption_pg,case=True)
    with native_adoption_pg[0][3](runtime=False) as (db,_):
        db.execute(text("UPDATE plan_generation_media SET confirmed_at=now() WHERE id=:id"),{"id":result.asset_id})
        db.execute(text("UPDATE plan_exercises SET video_url=:url WHERE id=1"),
            {"url":f"https://fixture.invalid/api/plans/jobs/job-1/media/{result.asset_id}/content"})
        db.execute(text("UPDATE plan_generation_jobs SET status='succeeded' WHERE id='job-1'"))
    with identity(9),native_adoption_pg[0][3]() as (db,repo):
        saved=repo.read_media_receipt(context=ticket.request.context,
            operation_key=f"media:{result.asset_id}:preview",recipient_asset_id=result.asset_id)
        assert repo.evaluate_media_use(saved,recipient_asset_id=result.asset_id).state=="allowed"
        assert db.query(ManagedMediaObject.id).all()==[(result.object_id,)]
        assert db.query(ManagedMediaObject).filter_by(id=other.object_id).count()==0
    with identity(8,2),native_adoption_pg[0][3]() as (db,repo):
        for key,value in dict(actor=8,clinic=1,job="job-1",read_asset=result.asset_id).items():
            repo._setting("app.source_permission_"+key,value)
        assert db.query(ManagedMediaObject).count()==0
