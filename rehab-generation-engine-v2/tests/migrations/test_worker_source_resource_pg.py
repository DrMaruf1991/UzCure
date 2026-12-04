"""Native adoption resolves source identity under a real worker claim.

SOURCE_PERMISSION_WORKER_RESOLVER_BASELINE=1 executes the expected-positive
probe against the existing owning-doctor-only API. All fixtures are isolated;
metadata resolution neither creates nor infers any source-use grant.
"""

import os
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.features.plan_generation.jobs.identity import get_worker_id
from tests.migrations.test_case_source_permissions_pg import case_pg as case_fixture, pg as pg_fixture
from tests.migrations.test_v1197_source_permissions import identity, proposal, use

pg = pg_fixture
case_pg = case_fixture


@pytest.fixture
def worker_pg(case_pg):
    _, _, _, session = case_pg
    with session(runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET status='running',worker_id=:worker,"
                        "attempt_count=2,heartbeat_at=clock_timestamp() WHERE id IN ('job-1','case-1')"),
                   {"worker":get_worker_id()})
    with identity(1), session() as (_, repo):
        scope = proposal("resource").scope.model_copy(update={"source_id":"worker-resolver"})
        resource_id = repo.create_resource(scope,public=True).id
    return case_pg,resource_id


def resolve(repo,resource_id,context=None,**updates):
    context = context or use().context
    if os.getenv("SOURCE_PERMISSION_WORKER_RESOLVER_BASELINE") == "1":
        return repo.resolve_media_resource(resource_id,context,source_uri_sha256="a"*64)
    args = dict(source_uri_sha256="a"*64,resource_version="1",worker_attempt=2)
    args.update(updates)
    return repo.resolve_plan_resource(resource_id,context,**args)


def test_pg_actual_worker_resolves_resource_without_impersonating_doctor(worker_pg):
    pg,resource_id = worker_pg
    with identity(None), pg[3]() as (_, repo):
        scope = resolve(repo,resource_id)
        assert scope.source_id == "worker-resolver" and scope.resource_id == "record"
        assert scope.context == UsageContext()


def test_pg_unlinked_worker_resolves_without_inventing_patient(worker_pg):
    pg,resource_id = worker_pg
    context = UsageContext(clinic_id=1,job_id="case-1",plan_revision=0)
    with identity(None), pg[3]() as (_, repo):
        assert resolve(repo,resource_id,context).resource_id == "record"


@pytest.mark.parametrize("mutation", [
    "UPDATE plan_generation_jobs SET attempt_count=3 WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET worker_id='another-worker' WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET status='succeeded' WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET heartbeat_at=clock_timestamp()-interval '41 seconds' WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET heartbeat_at=clock_timestamp()+interval '10 seconds' WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET heartbeat_at=NULL WHERE id='job-1'",
    "UPDATE plan_generation_jobs SET edit_count=1 WHERE id='job-1'",
    "UPDATE patients SET source_permission_erased_at=clock_timestamp() WHERE id=10",
])
def test_pg_worker_resource_resolution_rechecks_live_claim_and_revision(worker_pg,mutation):
    pg,resource_id = worker_pg
    with pg[3](runtime=False) as (db, _):
        db.execute(text(mutation))
    with identity(None), pg[3]() as (db, repo):
        with pytest.raises(PermissionAuthorityError):
            resolve(repo,resource_id)
        for setting in ("actor","clinic","job","worker","attempt","read_asset","catalogue"):
            assert db.execute(text("SELECT current_setting(:key,true)"),
                              {"key":"app.source_permission_"+setting}).scalar() in (None,"")


@pytest.mark.parametrize("context", [
    UsageContext(clinic_id=2,patient_id=10,job_id="job-1",plan_revision=0),
    UsageContext(clinic_id=1,patient_id=20,job_id="job-1",plan_revision=0),
    UsageContext(clinic_id=1,job_id="job-1",plan_revision=0),
    UsageContext(clinic_id=1,patient_id=10,job_id="case-1",plan_revision=0),
])
def test_pg_worker_resource_resolution_requires_exact_clinical_context(worker_pg,context):
    pg,resource_id = worker_pg
    with identity(None), pg[3]() as (_, repo), pytest.raises(PermissionAuthorityError):
        resolve(repo,resource_id,context)


@pytest.mark.parametrize("changes", [
    {"source_uri_sha256":"f"*64}, {"resource_version":"other-version"},
    {"worker_attempt":1}, {"worker_attempt":None},
])
def test_pg_worker_resolver_never_accepts_mismatched_source_or_attempt(worker_pg,changes):
    pg,resource_id = worker_pg
    with identity(None), pg[3]() as (_, repo), pytest.raises(PermissionAuthorityError):
        resolve(repo,resource_id,**changes)


def test_pg_worker_cannot_borrow_an_authenticated_doctor_identity(worker_pg):
    pg,resource_id = worker_pg
    with identity(2), pg[3]() as (_, repo), pytest.raises(PermissionAuthorityError):
        resolve(repo,resource_id)


def test_pg_worker_resource_selector_cannot_read_another_clinic(worker_pg):
    pg,_ = worker_pg
    with identity(1), pg[3]() as (_, repo):
        scope = proposal("resource",2).scope.model_copy(update={"source_id":"private-clinic-two"})
        private_id = repo.create_resource(scope,public=False).id
    with identity(None), pg[3]() as (_, repo), pytest.raises(PermissionAuthorityError):
        resolve(repo,private_id)


def test_pg_worker_metadata_resolution_is_not_a_grant_or_usage(worker_pg):
    pg,resource_id = worker_pg
    with identity(None), pg[3]() as (db, repo):
        scope = resolve(repo,resource_id)
        missing_authority = use().model_copy(update={"source_id":scope.source_id})
        with pytest.raises(PermissionAuthorityError,match="permission_missing"):
            repo.evaluate_plan_use(missing_authority,worker_attempt=2)
        # No actual source-authorized receipt was committed by the resolver.
        assert db.execute(text("SELECT count(*) FROM source_permission_usage WHERE operation_key='native-resolver'")).scalar() == 0


def test_pg_readonly_resolution_never_takes_job_row_lock_before_dataset(worker_pg):
    pg,resource_id = worker_pg
    observed = []
    with identity(None), pg[3]() as (db, repo):
        connection = db.connection()
        def capture(conn,cursor,statement,parameters,context,executemany):
            observed.append(statement)
        event.listen(connection,"before_cursor_execute",capture)
        try:
            resolve(repo,resource_id)
        finally:
            event.remove(connection,"before_cursor_execute",capture)
        assert not any("FOR UPDATE" in statement.upper() for statement in observed)
        barrier = next(i for i,s in enumerate(observed) if "pg_advisory_xact_lock" in s)
        permission_read = next(i for i,s in enumerate(observed) if "FROM source_permission_resources" in s)
        assert barrier < permission_read
        with pg[3](runtime=False) as (other, _):
            assert other.execute(text("SELECT id FROM plan_generation_jobs WHERE id='job-1' FOR UPDATE NOWAIT")).scalar() == "job-1"


def test_pg_existing_consumer_retains_exclusive_job_fence(worker_pg):
    pg,_ = worker_pg
    with identity(None), pg[3]() as (_, repo):
        repo._consumer(use(),2)
        with pytest.raises(DBAPIError) as failure:
            with pg[3](runtime=False) as (other, _):
                other.execute(text("SELECT id FROM plan_generation_jobs WHERE id='job-1' FOR UPDATE NOWAIT"))
        assert getattr(failure.value.orig,"pgcode",None) == "55P03"


def test_pg_unknown_resource_fails_closed(worker_pg):
    pg,_ = worker_pg
    with identity(None), pg[3]() as (_, repo), pytest.raises(PermissionAuthorityError):
        resolve(repo,str(uuid4()))
