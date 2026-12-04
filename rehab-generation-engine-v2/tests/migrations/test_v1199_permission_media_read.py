"""Real restricted PostgreSQL recipient reads cannot become authority writes."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.exercise_library import ExerciseLibrary
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.nurse_visit import NurseVisit
from app.models.territory import (
    TerritoryLevel, Territory, CareOrganization, CareOrganizationMember, TerritorialAssignment,
)
from tests.migrations.test_v1197_source_permissions import (
    pg as pg_fixture, identity, issue_pair, use, proposal,
)
from tests.fixture_schema import create_tables

pg = pg_fixture
ASSET = "12345678-1234-1234-1234-123456789012"
OPERATION = f"media:{ASSET}:preview"


def test_live_and_frozen_policies_have_no_unintended_sqlalchemy_parameters():
    from app.db.source_permission_rls import TABLES, policy_sql

    path = Path(__file__).resolve().parents[2] / "alembic/frozen/permission_media_read_20261008.py"
    spec = importlib.util.spec_from_file_location("media_read_policy_test",path)
    frozen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(frozen)
    for factory in (policy_sql,frozen.policy_sql):
        for table in TABLES:
            for statement in factory(table):
                assert not text(statement)._bindparams, statement


def migration():
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1199_permission_media_read.py"
    spec = importlib.util.spec_from_file_location("permission_media_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare(pg):
    _, schema, role, session = pg
    with session(runtime=False) as (db, _):
        for sql in (
            "ALTER TABLE patients ADD COLUMN user_id integer",
            "ALTER TABLE plan_generation_jobs ADD COLUMN plan_id integer",
            "UPDATE patients SET user_id=CASE id WHEN 10 THEN 9 ELSE 8 END",
            "INSERT INTO users VALUES (9,'patient',true),(8,'patient',true),(7,'caregiver',true),"
            "(11,'doctor',true),(12,'nurse',true),(13,'nurse',true),(14,'gp',true)",
            "CREATE TABLE rehab_plans(id integer PRIMARY KEY,clinic_id integer,patient_id integer,is_approved boolean,status text)",
            "CREATE TABLE plan_exercises(id integer PRIMARY KEY,plan_id integer,clinic_id integer,video_url text)",
            "CREATE TABLE caregiver_links(id integer,caregiver_user_id integer,patient_id integer,is_active boolean,accepted_at timestamptz,can_view_exercises boolean)",
            "INSERT INTO rehab_plans VALUES(1,1,10,true,'delivered')",
            f"INSERT INTO plan_exercises VALUES(1,1,1,'https://api.example/api/plans/jobs/job-1/media/{ASSET}/content')",
            "UPDATE plan_generation_jobs SET plan_id=1 WHERE id='job-1'",
            "INSERT INTO caregiver_links VALUES(1,7,10,true,now(),true)",
        ):
            db.execute(text(sql))
        # Territorial authorization loads complete ORM rows. Build the real
        # table contracts and their FK parents rather than a policy-only shape
        # that masks missing columns in the central application guard.
        for model in (
            DoctorPatient, DoctorClinicMembership, NurseVisit, TerritoryLevel,
            Territory, CareOrganization, CareOrganizationMember, TerritorialAssignment,
        ):
            create_tables(db.connection(), model)
        now = datetime.now(timezone.utc)
        seeds = (
            (DoctorPatient, dict(id=1, doctor_id=11, patient_id=10, clinic_id=1)),
            (DoctorClinicMembership, dict(id=1, doctor_user_id=3, clinic_id=1)),
            (NurseVisit, dict(
                id=1, patient_id=10, patient_name="Synthetic patient", patient_address="Synthetic address",
                visit_type="home_rehab", scheduled_date=now.date(), scheduled_time="10:00",
                assigned_nurse="Synthetic nurse", assigned_nurse_user_id=12,
            )),
            (TerritoryLevel, dict(id=1, code="test-level", label="Synthetic level", depth=0)),
            (Territory, dict(id=1, code="test-area", name="Synthetic area", level_id=1)),
            (CareOrganization, dict(id=1, code="test-org", name="Synthetic team", territory_id=1)),
            (CareOrganization, dict(id=2, code="other-org", name="Other team", territory_id=1)),
            (CareOrganizationMember, dict(
                id=1, organization_id=1, user_id=13, member_role="patronage_nurse",
                effective_from=now-timedelta(days=1),
            )),
            (CareOrganizationMember, dict(
                id=2, organization_id=1, user_id=14, member_role="gp",
                effective_from=now-timedelta(days=1),
            )),
            (TerritorialAssignment, dict(
                id=1, patient_id=10, territory_id=1, organization_id=1,
                nurse_user_id=13, gp_user_id=14,
            )),
        )
        for model, values in seeds:
            db.execute(model.__table__.insert().values(**values))
        # Current ORM references must retain their real FK parents. Install
        # the actual native foundation rather than weakening those FKs or
        # constructing an outdated media table which hides missing columns.
        path = Path(__file__).resolve().parents[2] / "alembic/versions/v1201_managed_media_objects.py"
        spec = importlib.util.spec_from_file_location("media_fixture_native_foundation", path)
        native = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(native)
        with Operations.context(MigrationContext.configure(db.connection())):
            native.upgrade()
        create_tables(db.connection(), ExerciseLibrary)
        create_tables(db.connection(), PlanGenerationMedia)
        db.add(PlanGenerationMedia(
            id=ASSET, job_id="job-1", clinic_id=1, doctor_id=2, patient_id=10,
            exercise_path="phases.0.exercises.0", exercise_fingerprint="c"*64,
            preview_revision=0, confirmed_revision=0, source_url="https://example.test/a.mp4",
            source_url_sha="a"*64, preview_token="synthetic-preview-token",
            content_type="video/mp4", content_sha256="b"*64, content_size=1,
            content_base64="AA==", expires_at=now+timedelta(hours=1),
            previewed_at=now, confirmed_at=now,
        ))
        db.flush()
        with Operations.context(MigrationContext.configure(db.connection())):
            migration().upgrade()
            migration().downgrade()
            migration().upgrade()
        db.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}"))
    with identity(1), session() as (_, repo):
        grants = issue_pair(repo)
    with identity(2), session() as (_, repo):
        repo.record_usage(use(), operation_key=OPERATION)
    return grants


@pytest.mark.parametrize("actor", [9, 7, 11, 3, 12, 13, 14], ids=[
    "patient", "caregiver", "nonowning-doctor", "clinic-admin", "visit-nurse",
    "territorial-nurse", "territorial-gp",
])
def test_pg_actual_published_recipient_reads_current_rights_without_issuing_usage(pg, actor):
    prepare(pg)
    _, _, _, session = pg
    with identity(actor), session() as (db, repo):
        request = repo.read_media_receipt(
            context=use().context, operation_key=OPERATION, recipient_asset_id=ASSET,
        )
        assert repo.evaluate_media_use(request, recipient_asset_id=ASSET).state == "allowed"
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 1
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request, operation_key="unauthorized-recipient-use")
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0


@pytest.mark.parametrize("actor,mutation", [
    (11, "UPDATE doctor_patient SET status='paused'"),
    (11, "UPDATE doctor_patient SET status='completed',episode_ended_at=now()"),
    (11, "UPDATE doctor_patient SET clinic_id=2"),
    (3, "UPDATE doctor_clinic_memberships SET status='suspended'"),
    (3, "UPDATE doctor_clinic_memberships SET status='left',left_at=now()"),
    (3, "UPDATE doctor_clinic_memberships SET clinic_id=2"),
    (12, "UPDATE nurse_visits SET assigned_nurse_user_id=13"),
    (12, "DELETE FROM nurse_visits"),
    (13, "UPDATE territorial_assignments SET status='closed'"),
    (14, "UPDATE territorial_assignments SET status='closed'"),
    (13, "UPDATE care_organization_members SET is_active=false WHERE user_id=13"),
    (14, "UPDATE care_organization_members SET is_active=false WHERE user_id=14"),
    (13, "UPDATE care_organization_members SET effective_from=now()+interval '1 day' WHERE user_id=13"),
    (14, "UPDATE care_organization_members SET effective_from=now()+interval '1 day' WHERE user_id=14"),
    (13, "UPDATE care_organization_members SET effective_to=now()-interval '1 second' WHERE user_id=13"),
    (14, "UPDATE care_organization_members SET effective_to=now()-interval '1 second' WHERE user_id=14"),
    (13, "UPDATE care_organization_members SET member_role='gp' WHERE user_id=13"),
    (14, "UPDATE care_organization_members SET member_role='patronage_nurse' WHERE user_id=14"),
    (13, "UPDATE territorial_assignments SET organization_id=2"),
    (14, "UPDATE territorial_assignments SET organization_id=2"),
])
def test_pg_withdrawn_care_relationship_invalidates_an_already_bound_read_marker(pg, actor, mutation):
    prepare(pg)
    _, _, _, session = pg
    with identity(actor), session() as (db, repo):
        repo.read_media_receipt(
            context=use().context, operation_key=OPERATION, recipient_asset_id=ASSET,
        )
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 1
        with session(runtime=False) as (owner, _):
            owner.execute(text(mutation))
        # Existing GUCs are not reusable proof of an ended relationship. Test
        # the database predicate before the repository clears/rebinds them.
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0
        with pytest.raises(PermissionAuthorityError):
            repo.read_media_receipt(
                context=use().context, operation_key=OPERATION, recipient_asset_id=ASSET,
            )
        assert db.execute(text("SELECT current_setting('app.source_permission_actor',true),"
                               "current_setting('app.source_permission_read_asset',true)")).one() == ("", "")


@pytest.mark.parametrize("actor", [11, 3, 12, 13, 14])
def test_pg_inactive_care_actor_cannot_keep_a_previously_valid_recipient_marker(pg, actor):
    prepare(pg)
    _, _, _, session = pg
    with identity(actor), session() as (db, repo):
        repo.read_media_receipt(
            context=use().context, operation_key=OPERATION, recipient_asset_id=ASSET,
        )
        with session(runtime=False) as (owner, _):
            owner.execute(text("UPDATE users SET is_active=false WHERE id=:actor"), {"actor": actor})
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0
        with pytest.raises(PermissionAuthorityError):
            repo.read_media_receipt(
                context=use().context, operation_key=OPERATION, recipient_asset_id=ASSET,
            )


@pytest.mark.parametrize("mutation", [
    "UPDATE users SET is_active=false WHERE id=9",
    "UPDATE patients SET user_id=8 WHERE id=10",
    "UPDATE patients SET source_permission_erased_at=now() WHERE id=10",
    "UPDATE rehab_plans SET is_approved=false",
    "UPDATE rehab_plans SET status='approved'",
    "UPDATE plan_exercises SET video_url='https://example.test/other.mp4'",
    "UPDATE plan_generation_media SET confirmed_at=NULL",
])
def test_pg_stale_or_wrong_recipient_never_retains_read_principal(pg, mutation):
    prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        db.execute(text(mutation))
    with identity(9), session() as (db, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                    recipient_asset_id=ASSET)
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0


def test_pg_read_marker_and_bypass_do_not_authorize_other_patient_or_any_insert(pg):
    prepare(pg)
    _, _, _, session = pg
    with identity(8), session() as (db, _):
        db.execute(text("SELECT set_config('app.bypass_rls','on',true),"
            "set_config('app.source_permission_actor','8',true),"
            "set_config('app.source_permission_clinic','1',true),"
            "set_config('app.source_permission_job','job-1',true),"
            "set_config('app.source_permission_read_asset',:asset,true)"), {"asset":ASSET})
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0
    with identity(9), session() as (db, repo):
        repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                recipient_asset_id=ASSET)
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.execute(text("INSERT INTO source_permission_resources"
                    "(id,scope_key,source_id,dataset_id,created_by,created_at)"
                    "VALUES('forbidden','public','s','d',9,now())"))


def test_pg_recipient_saved_receipt_does_not_outlive_current_revocation(pg):
    grants = prepare(pg)
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        repo.revoke(grants[1].grant_id, expected_revision=1, reason_reference="withdrawn")
    with identity(9), session() as (_, repo):
        request = repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                         recipient_asset_id=ASSET)
        with pytest.raises(PermissionAuthorityError):
            repo.evaluate_media_use(request, recipient_asset_id=ASSET)


@pytest.mark.parametrize("mutation", [
    "UPDATE caregiver_links SET is_active=false",
    "UPDATE caregiver_links SET accepted_at=NULL",
    "UPDATE caregiver_links SET can_view_exercises=false",
])
def test_pg_caregiver_relationship_and_exercise_consent_are_current(pg, mutation):
    prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        db.execute(text(mutation))
    with identity(7), session() as (db, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                    recipient_asset_id=ASSET)
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0


def test_pg_failed_recipient_auth_clears_prior_asset_and_platform_admin_principal(pg):
    prepare(pg)
    _, _, _, session = pg
    with identity(9), session() as (db, repo):
        repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                recipient_asset_id=ASSET)
        with identity(1), pytest.raises(PermissionAuthorityError):
            repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                    recipient_asset_id=ASSET)
        assert db.execute(text("SELECT current_setting('app.source_permission_actor',true),"
                               "current_setting('app.source_permission_read_asset',true)")).one() == ("", "")
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar_one() == 0


def test_pg_clinic_change_cannot_reuse_a_recipient_marker(pg):
    prepare(pg)
    _, _, _, session = pg
    with identity(9,2), session() as (db, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.read_media_receipt(context=use().context, operation_key=OPERATION,
                                    recipient_asset_id=ASSET)
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0


@pytest.mark.parametrize("clinical", [
    {"patient_id":10}, {"job_id":"job-1"}, {"plan_revision":0},
    {"exercise_fingerprint":"f"*64},
])
def test_pg_registration_does_not_drop_patient_owned_resource_context(pg, clinical):
    from app.features.plan_generation.domain.source_permissions import UsageContext

    grants = prepare(pg)
    _, _, _, session = pg
    with identity(1), session() as (db, repo):
        repo.read_grant(grants[0].grant_id)
        before = db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar_one()
        scope = proposal("resource").scope.model_copy(update={
            "context":UsageContext(clinic_id=1,**clinical),
        })
        with pytest.raises(PermissionAuthorityError,match="Resource registration"):
            repo.create_resource(scope,public=False)
        assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar_one() == before
