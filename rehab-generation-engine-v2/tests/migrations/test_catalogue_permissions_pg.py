"""Clinic-only permission reads under the real restricted PostgreSQL role.

SOURCE_PERMISSION_CATALOGUE_BASELINE=1 retains actual frozen v1200 policies for
the causal expected-positive RED. No mocked grant, actor or evaluator is used.
Default mode explicitly installs parent-owned v1202 in each disposable schema.
"""

import importlib.util
import os
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.features.plan_generation.domain.source_permissions import PermissionObligations, UsageContext
from app.features.plan_generation.infrastructure.catalogue_permissions import CatalogueSourcePermissions
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.models.doctor import Doctor
from app.models.doctor_review import DoctorReview
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.source_permission import SourcePermissionGrant
from tests.migrations.test_case_source_permissions_pg import case_pg as case_fixture, pg as pg_fixture
from tests.migrations.test_v1197_source_permissions import identity, proposal, use
from tests.fixture_schema import create_tables


def request():
    return use().model_copy(update={
        "dataset_id":"catalogue", "use_scope":"clinic", "context":UsageContext(clinic_id=1),
    })


def seed(repo, *, scopes=frozenset({"clinic"})):
    grants = []
    for layer in ("source", "resource"):
        draft = proposal(layer, 1)
        draft = draft.model_copy(update={
            "scope":draft.scope.model_copy(update={"dataset_id":"catalogue"}),
            "obligations":PermissionObligations(allowed_use_scopes=scopes),
        })
        resource = repo.create_resource(draft.scope.model_copy(update={"context":UsageContext()}), public=True)
        grants.append(repo.issue(resource.id, draft))
    return grants


case_pg = case_fixture
pg = pg_fixture


@pytest.fixture
def catalogue_pg(case_pg):
    _, schema, role, session = case_pg
    with session(runtime=False) as (db, _):
        db.execute(text("ALTER TABLE clinics ADD COLUMN is_active boolean NOT NULL DEFAULT TRUE"))
        create_tables(db.connection(), Doctor)
        create_tables(db.connection(), DoctorReview)
        db.execute(Doctor.__table__.insert().values(user_id=2, is_verified=True))
        db.execute(DoctorClinicMembership.__table__.insert().values(id=2, doctor_user_id=2, clinic_id=1))
        db.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}"))
        if os.getenv("SOURCE_PERMISSION_CATALOGUE_BASELINE") != "1":
            directory = Path(__file__).resolve().parents[2] / "alembic/versions"
            paths = list(directory.glob("v1202*.py"))
            assert len(paths) == 1, "One explicit catalogue integration migration required"
            spec = importlib.util.spec_from_file_location("catalogue_integration_test", paths[0])
            migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration)
            with Operations.context(MigrationContext.configure(db.connection())):
                migration.upgrade()
    return case_pg


def test_pg_verified_member_reads_and_admits_clinic_source_without_fake_job(catalogue_pg):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (db, repo):
        grants = seed(repo)
        resource_id = db.query(SourcePermissionGrant.resource_id).filter_by(id=grants[-1].grant_id).scalar()
    with identity(2), session() as (db, _):
        adapter = CatalogueSourcePermissions(db)
        assert adapter.resolve_resource(resource_id, clinic_id=1, source_uri_sha256="a"*64).resource_id == "record"
        assert adapter.evaluate_use(request()).state == "allowed"
        for setting in ("actor", "clinic", "job", "worker", "attempt", "read_asset", "catalogue"):
            assert db.execute(text("SELECT current_setting(:key,true)"),
                              {"key":"app.source_permission_"+setting}).scalar() in (None, "")


@pytest.mark.parametrize("actor,mutation", [
    (None,None), (999,None), (1,None), (3,None),
    (2,"UPDATE users SET is_active=FALSE WHERE id=2"),
    (2,"UPDATE doctors SET is_verified=FALSE WHERE user_id=2"),
    (2,"DELETE FROM doctors WHERE user_id=2"),
    (2,"UPDATE doctor_clinic_memberships SET status='suspended' WHERE doctor_user_id=2"),
    (2,"UPDATE doctor_clinic_memberships SET status='left',left_at=now() WHERE doctor_user_id=2"),
    (2,"UPDATE doctor_clinic_memberships SET clinic_id=2 WHERE doctor_user_id=2"),
    (2,"UPDATE clinics SET is_active=FALSE WHERE id=1"),
])
def test_pg_catalogue_rejects_missing_withdrawn_or_wrong_actual_actor(catalogue_pg, actor, mutation):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (_, repo):
        seed(repo)
    if mutation:
        with session(runtime=False) as (db, _):
            db.execute(text(mutation))
    with identity(actor), session() as (db, _):
        adapter = CatalogueSourcePermissions(db)
        with pytest.raises(PermissionAuthorityError):
            adapter.evaluate_use(request())
        assert db.execute(text("SELECT current_setting('app.source_permission_catalogue',true)")).scalar() == ""
        assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() == 0


def test_pg_catalogue_marker_cannot_bypass_actual_membership(catalogue_pg):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (_, repo):
        seed(repo)
    with identity(4,2), session() as (db, repo):
        for key,value in (("actor",4),("clinic",1),("catalogue","read")):
            repo._setting("app.source_permission_"+key,value)
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() == 0


def test_pg_catalogue_cannot_read_patient_scoped_history_or_issue_usage(catalogue_pg):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (db, repo):
        grants = seed(repo)
        head = db.query(SourcePermissionGrant).filter_by(id=grants[-1].grant_id).one()
        private = proposal("resource",1)
        private = private.model_copy(update={"scope":private.scope.model_copy(update={
            "dataset_id":"catalogue", "context":use().context,
        })})
        patient_grant = repo.issue(head.resource_id,private)
    with identity(2), session() as (db, repo):
        adapter = CatalogueSourcePermissions(db)
        with adapter._principal(1):
            assert db.execute(text("SELECT count(*) FROM source_permission_grants WHERE id=:id"),
                              {"id":patient_grant.grant_id}).scalar() == 0
            assert db.execute(text("SELECT count(*) FROM source_permission_revisions WHERE grant_id=:id"),
                              {"id":patient_grant.grant_id}).scalar() == 0
            for table in ("source_permission_events","source_permission_usage","source_permission_dependencies"):
                assert db.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
            assert db.execute(text("UPDATE source_permission_grants SET current_revision=current_revision+1")).rowcount == 0
            with pytest.raises(DBAPIError):
                with db.begin_nested():
                    db.execute(text("INSERT INTO source_permission_grants(id,resource_id,scope_key,clinic_id,current_revision) "
                                    "SELECT 'forged-grant',resource_id,scope_key,clinic_id,1 FROM source_permission_grants LIMIT 1"))
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request(),operation_key="catalogue-is-not-a-job")


def test_pg_catalogue_revocation_and_plan_only_grants_remain_denied(catalogue_pg):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (_, repo):
        grants = seed(repo)
    with identity(2), session() as (db, _):
        assert CatalogueSourcePermissions(db).evaluate_use(request()).state == "allowed"
    with identity(1), session() as (_, repo):
        repo.revoke(grants[-1].grant_id,expected_revision=1,reason_reference="synthetic-withdrawal")
    with identity(2), session() as (db, _):
        with pytest.raises(PermissionAuthorityError,match="revoked"):
            CatalogueSourcePermissions(db).evaluate_use(request())


def test_pg_real_verified_other_clinic_member_cannot_borrow_private_grants(catalogue_pg):
    _, _, _, session = catalogue_pg
    with session(runtime=False) as (db, _):
        db.execute(Doctor.__table__.insert().values(user_id=4,is_verified=True))
        db.execute(DoctorClinicMembership.__table__.insert().values(id=3,doctor_user_id=4,clinic_id=2))
    with identity(1), session() as (db, repo):
        grants = seed(repo)
        resource_id = db.query(SourcePermissionGrant.resource_id).filter_by(id=grants[-1].grant_id).scalar()
    with identity(4,2), session() as (db, _):
        adapter = CatalogueSourcePermissions(db)
        # Public source metadata is legitimately visible, but the clinical
        # tenant's grants do not become public through their resource parent.
        assert adapter.resolve_resource(resource_id,clinic_id=2,source_uri_sha256="a"*64).resource_id == "record"
        with adapter._principal(2):
            assert db.execute(text("SELECT count(*) FROM source_permission_grants WHERE clinic_id=1")).scalar() == 0
            assert db.execute(text("SELECT count(*) FROM source_permission_revisions WHERE clinic_id=1")).scalar() == 0
        with pytest.raises(PermissionAuthorityError,match="permission_missing"):
            adapter.evaluate_use(request().model_copy(update={"context":UsageContext(clinic_id=2)}))


@pytest.mark.parametrize("mutation", [
    "UPDATE doctors SET is_verified=FALSE WHERE user_id=2",
    "DELETE FROM doctors WHERE user_id=2",
    "UPDATE doctor_clinic_memberships SET status='left',left_at=now() WHERE doctor_user_id=2",
    "UPDATE users SET is_active=FALSE WHERE id=2",
    "UPDATE clinics SET is_active=FALSE WHERE id=1",
])
def test_pg_sql_catalogue_mode_itself_rechecks_withdrawn_authority(catalogue_pg,mutation):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (_, repo):
        seed(repo)
    with session(runtime=False) as (db, _):
        db.execute(text(mutation))
    with identity(2), session() as (db, repo):
        for key,value in (("actor",2),("clinic",1),("catalogue","read")):
            repo._setting("app.source_permission_"+key,value)
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        for table in ("source_permission_resources","source_permission_grants","source_permission_revisions"):
            assert db.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


def test_pg_failed_base_authority_call_clears_old_catalogue_mode(catalogue_pg):
    _, _, _, session = catalogue_pg
    with identity(1), session() as (_, repo):
        grants = seed(repo)
    with identity(2), session() as (db, repo):
        adapter = CatalogueSourcePermissions(db)
        with adapter._principal(1):
            assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() > 0
            with pytest.raises(PermissionAuthorityError,match="administrator"):
                repo.read_grant(grants[-1].grant_id)
            assert db.execute(text("SELECT current_setting('app.source_permission_catalogue',true)")).scalar() == ""
            assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() == 0


@pytest.mark.parametrize("table", [
    "source_permission_resources", "source_permission_grants", "source_permission_revisions",
    "source_permission_events", "source_permission_usage", "source_permission_dependencies",
])
def test_pg_catalogue_read_principal_cannot_insert_any_permission_record(catalogue_pg,table):
    _, _, _, session = catalogue_pg
    # Read one complete real row with trusted fixture authority, then attempt
    # to insert its valid shape as the catalogue role inside a savepoint. Keep
    # original keys: actual RLS refusal must happen before uniqueness checking.
    with session(runtime=False) as (db, _):
        row = db.execute(text(f"SELECT to_jsonb(t) FROM {table} t LIMIT 1")).scalar_one()
    import json
    with identity(2), session() as (db, _):
        adapter = CatalogueSourcePermissions(db)
        with adapter._principal(1):
            with pytest.raises(DBAPIError) as failure:
                with db.begin_nested():
                    db.execute(text(f"INSERT INTO {table} SELECT * FROM json_populate_record(NULL::{table},CAST(:row AS json))"),
                               {"row":json.dumps(row)})
            assert getattr(failure.value.orig,"pgcode",None) == "42501", str(failure.value.orig)
