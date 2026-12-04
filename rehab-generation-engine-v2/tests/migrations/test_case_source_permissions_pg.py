"""Case-only jobs retain actual clinic/job/claim fences without invented patients.

SOURCE_PERMISSION_CASE_BASELINE=1 runs selected RED probes against frozen v1199.
The default explicitly upgrades each disposable schema to v1200. This module
does not relax the shared restricted-role fixture or touch a clinical schema.
"""

import importlib.util
import os
from pathlib import Path
import re
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from app.db.source_permission_rls import TABLES
from app.models.source_permission import SourcePermissionUsage

from app.features.plan_generation.domain.source_permissions import (
    PermissionObligations, PermissionRequest, UsageContext,
)
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.features.plan_generation.jobs.identity import get_worker_id
from tests.migrations.test_v1197_source_permissions import (
    pg as pg_fixture, identity, proposal, use,
)
from tests.migrations.test_v1199_permission_media_read import prepare

pg = pg_fixture


def test_case_live_and_frozen_policies_match_without_sql_bind_parameters():
    from app.db import source_permission_rls as live

    directory = Path(__file__).resolve().parents[2] / "alembic/frozen"
    modules = []
    for name in ("permission_case_use_20261008.py", "permission_media_read_20261008.py",
                 "permission_catalogue_read_20261008.py"):
        spec = importlib.util.spec_from_file_location("case_policy_parity_" + name[:-3], directory / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
    frozen, previous, current = modules
    assert frozen.RECIPIENT == previous.RECIPIENT == live.RECIPIENT
    for table in TABLES:
        assert live.policy_sql(table) == current.policy_sql(table)
        historical = frozen.policy_sql(table)
        latest = current.policy_sql(table)
        # Catalogue admission changes SELECT on source metadata only. All
        # historical writes, job/recipient fences and other tables stay exact.
        assert len(historical) == len(latest)
        for old, new in zip(historical, latest):
            if table in TABLES[:3] and old.startswith("CREATE POLICY permission_read"):
                assert frozen.CONSUMER == current.CONSUMER
                assert frozen.RECIPIENT == current.RECIPIENT
            else:
                assert old == new
        for statement in frozen.policy_sql(table):
            assert not text(statement)._bindparams, statement


def case_migration():
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1200_case_source_permissions.py"
    spec = importlib.util.spec_from_file_location("case_permission_migration_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def case_pg(pg):
    prepare(pg)  # Faithful clinical tables and the actual frozen v1199 policies.
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        db.execute(text("INSERT INTO plan_generation_jobs "
                        "(id,doctor_id,patient_id,clinic_id,edit_count,status,attempt_count) "
                        "VALUES ('case-1',2,NULL,1,0,'succeeded',1)"))
        if os.getenv("SOURCE_PERMISSION_CASE_BASELINE") != "1":
            with Operations.context(MigrationContext.configure(db.connection())):
                case_migration().upgrade()
    return pg


def case_request(**context_updates):
    material = use().model_dump()
    material["dataset_id"] = "case-dataset"
    material["use_scope"] = "case"
    material["context"] = UsageContext(
        **{"clinic_id": 1, "patient_id": None, "job_id": "case-1", "plan_revision": 0,
           **context_updates}
    )
    return PermissionRequest(**material)


def issue_case_pair(repo):
    grants = []
    for layer in ("source", "resource"):
        draft = proposal(layer, clinic=1)
        draft = draft.model_copy(update={
            "scope": draft.scope.model_copy(update={"dataset_id": "case-dataset"}),
            "obligations": PermissionObligations(allowed_use_scopes=frozenset({"case"})),
        })
        resource = repo.create_resource(
            draft.scope.model_copy(update={"context": UsageContext()}), public=True,
        )
        grants.append(repo.issue(resource.id, draft))
    return grants


def test_pg_case_owner_can_read_source_identity_without_a_fake_patient(case_pg):
    _, _, _, session = case_pg
    with identity(2), session() as (db, repo):
        repo._consumer(case_request(), None)
        assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar_one() == 2


def test_pg_case_usage_schema_accepts_absent_patient(case_pg):
    _, _, _, session = case_pg
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT is_nullable FROM information_schema.columns "
                               "WHERE table_schema=current_schema() "
                               "AND table_name='source_permission_usage' "
                               "AND column_name='patient_id'")).scalar_one() == "YES"


def test_pg_case_owner_records_exact_receipt_and_idempotent_replay(case_pg):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        issue_case_pair(repo)
    with identity(2), session() as (db, repo):
        assert repo.evaluate_plan_use(case_request()).state == "allowed"
        receipt = repo.record_usage(case_request(), operation_key="case-storage")
        repeated = repo.record_usage(case_request(), operation_key="case-storage")
        assert receipt.id == repeated.id
        assert (receipt.patient_id, receipt.job_id, receipt.clinic_id, receipt.plan_revision) == (
            None, "case-1", 1, 0,
        )
        assert receipt.actor_id == 2 and receipt.worker_id is None
        assert db.execute(text("SELECT count(*) FROM source_permission_dependencies "
                               "WHERE usage_id=:id"), {"id": receipt.id}).scalar_one() == 2


@pytest.mark.parametrize("job_id,patient_id", [("case-1", 10), ("job-1", None)])
def test_pg_usage_insert_checks_null_safe_exact_job_patient(case_pg, job_id, patient_id):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        issue_case_pair(repo)
    with identity(2), session() as (db, repo):
        receipt = repo.record_usage(case_request(), operation_key="original-case")
        repo._consumer(case_request() if job_id == "case-1" else use(), None)
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.add(SourcePermissionUsage(
                    id=str(uuid4()), scope_key=receipt.scope_key, clinic_id=receipt.clinic_id,
                    patient_id=patient_id, job_id=job_id, plan_revision=0,
                    actor_id=2, worker_id=None, worker_attempt=None,
                    operation_key="forged-case-patient", request_snapshot=receipt.request_snapshot,
                    decision_fingerprint=receipt.decision_fingerprint, recorded_at=receipt.recorded_at,
                ))
                db.flush()


def test_pg_case_worker_receipt_requires_current_attempt(case_pg):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        issue_case_pair(repo)
    with session(runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET status='running',worker_id=:worker,"
                        "attempt_count=2,heartbeat_at=clock_timestamp() WHERE id='case-1'"),
                   {"worker": get_worker_id()})
    with identity(None), session() as (_, repo):
        assert repo.evaluate_plan_use(case_request(), worker_attempt=2).state == "allowed"
        receipt = repo.record_usage(case_request(), operation_key="case-worker", worker_attempt=2)
        assert receipt.patient_id is None and receipt.worker_attempt == 2
        assert receipt.actor_id is None and receipt.worker_id == get_worker_id()
    with session(runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET attempt_count=3 WHERE id='case-1'"))
    with identity(None), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError, match="claim"):
            repo.record_usage(case_request(), operation_key="stale-worker", worker_attempt=2)


def test_pg_plan_grants_do_not_expand_to_case_use(case_pg):
    _, _, _, session = case_pg
    with identity(2), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError):
            request = case_request().model_copy(update={"dataset_id": "dataset"})
            repo.record_usage(request, operation_key="not-authorized-by-plan-grant")


@pytest.mark.parametrize("context", [
    {"job_id": "job-1"}, {"clinic_id": 2}, {"plan_revision": 1}, {"job_id": "missing"},
])
def test_pg_case_cannot_omit_real_linked_patient_or_change_identity(case_pg, context):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        issue_case_pair(repo)
    with identity(2), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(case_request(**context), operation_key="wrong-context")


@pytest.mark.parametrize("actor", [None, 3, 4, 5, 999])
def test_pg_case_unrelated_or_inactive_actor_cannot_create_receipt(case_pg, actor):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        issue_case_pair(repo)
    with identity(actor), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(case_request(), operation_key="wrong-actor")


def test_pg_linked_erasure_still_denies_plan_and_null_patient_disguise(case_pg):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        issue_case_pair(repo)
    with session(runtime=False) as (db, _):
        db.execute(text("UPDATE patients SET source_permission_erased_at=clock_timestamp() WHERE id=10"))
    with identity(2), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(use(), operation_key="erased-plan")
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(case_request(job_id="job-1"), operation_key="erased-disguise")


@pytest.mark.parametrize("break_relationship", [
    "UPDATE plan_generation_jobs SET patient_id=99999 WHERE id='job-1'",
    "UPDATE patients SET clinic_id=2 WHERE id=10",
    "UPDATE patients SET source_permission_erased_at=clock_timestamp() WHERE id=10",
])
def test_pg_left_join_does_not_authorize_missing_mismatched_or_erased_patient(case_pg, break_relationship):
    _, _, _, session = case_pg
    with session(runtime=False) as (db, _):
        db.execute(text(break_relationship))
    with identity(2), session() as (db, _):
        # Test the actual database predicate independently of the earlier
        # repository guard. These GUCs are not accepted by an HTTP surface.
        for key, value in (("actor", "2"), ("clinic", "1"), ("job", "job-1")):
            db.execute(text("SELECT set_config(:key,:value,true)"),
                       {"key": "app.source_permission_" + key, "value": value})
        assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar_one() == 0


def test_pg_case_revocation_remains_current_on_replay(case_pg):
    _, _, _, session = case_pg
    with identity(1), session() as (_, repo):
        grants = issue_case_pair(repo)
    with identity(2), session() as (_, repo):
        repo.record_usage(case_request(), operation_key="case-before-revoke")
    with identity(1), session() as (_, repo):
        repo.revoke(grants[1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
    with identity(2), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError, match="revoked"):
            repo.record_usage(case_request(), operation_key="case-before-revoke")


@pytest.mark.parametrize("revoked", [False, True])
def test_pg_downgrade_refuses_case_authority_history_even_without_usage(case_pg, revoked):
    _, schema, _, session = case_pg
    with identity(1), session() as (_, repo):
        grants = issue_case_pair(repo)
        if revoked:
            for grant in grants:
                repo.revoke(grant.grant_id, expected_revision=1, reason_reference="withdrawn")
    with session(runtime=False) as (db, _):
        before = db.execute(text("SELECT count(*) FROM source_permission_revisions")).scalar_one()
        ordinary_owner(db, schema)
        assert db.execute(text("SELECT count(*) FROM source_permission_revisions")).scalar_one() == 0
        with pytest.raises(RuntimeError):
            with db.begin_nested():
                with Operations.context(MigrationContext.configure(db.connection())):
                    case_migration().downgrade()
        db.execute(text("RESET ROLE"))
        assert db.execute(text("SELECT count(*) FROM source_permission_revisions")).scalar_one() == before
        # The old prefix selector included six primary-key indexes: indexes
        # have no RLS and made bool_and false even with all six tables forced.
        # Inventory the exact protected tables, requiring none to be missing.
        protected = db.execute(text(
            "SELECT relname,relkind,relrowsecurity,relforcerowsecurity FROM pg_class "
            "WHERE relnamespace=current_schema()::regnamespace "
            "AND relname=ANY(:tables) ORDER BY relname"
        ), {"tables": list(TABLES)}).mappings().all()
        assert len(protected) == 6, protected
        assert {row["relname"] for row in protected} == set(TABLES), protected
        assert all(row["relkind"] == "r" and row["relrowsecurity"]
                   and row["relforcerowsecurity"] for row in protected), protected


def ordinary_owner(db, schema):
    owner = os.getenv("SOURCE_PERMISSION_TEST_MIGRATION_ROLE", "myrehabadmin")
    assert re.fullmatch(r"[a-z][a-z0-9_]*", owner)
    assert db.execute(text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=:role"),
                      {"role": owner}).one() == (False, False)
    db.execute(text(f"GRANT USAGE,CREATE ON SCHEMA {schema} TO {owner}"))
    db.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {owner}"))
    for table in TABLES:
        db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
    for function in ("guard_source_permission_history", "guard_source_permission_head"):
        db.execute(text(f"ALTER FUNCTION {function}() OWNER TO {owner}"))
    db.execute(text(f"SET LOCAL ROLE {owner}"))
    db.execute(text("SELECT set_config('app.source_permission_actor','',true)"))


def test_pg_legacy_only_downgrade_restores_frozen_v1199_and_preserves_history(case_pg):
    _, schema, _, session = case_pg
    with session(runtime=False) as (db, _):
        before = db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one()
        ordinary_owner(db, schema)
        with Operations.context(MigrationContext.configure(db.connection())):
            case_migration().downgrade()
        db.execute(text("RESET ROLE"))
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == before
        assert db.execute(text("SELECT is_nullable FROM information_schema.columns "
                               "WHERE table_schema=current_schema() AND table_name='source_permission_usage' "
                               "AND column_name='patient_id'")).scalar_one() == "NO"
    with identity(2), session() as (_, repo):
        assert repo.record_usage(use(), operation_key="linked-after-downgrade").patient_id == 10
    with session(runtime=False) as (db, _):
        with Operations.context(MigrationContext.configure(db.connection())):
            case_migration().upgrade()
