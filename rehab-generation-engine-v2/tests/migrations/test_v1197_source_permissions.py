"""Actual additive migration, strict runtime RLS and serialized authority use.

PostgreSQL tests require an explicitly named disposable test database and an
existing non-superuser/non-bypass runtime role. Every test uses its own schema;
no live clinical schema is read or mutated. No network providers are called.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
import re
from threading import Event
import time
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.rls_session import (
    set_current_clinic,
    set_current_user,
    reset_current_clinic,
    reset_current_user,
)
from app.db.source_permission_rls import TABLES, restrict_source_permission_privileges
from app.features.plan_generation.domain.source_permissions import (
    ActionPermission,
    GrantScope,
    PermissionAction,
    PermissionObligations,
    PermissionRequest,
    UsageContext,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionDraft,
    PermissionAuthorityError,
    SourcePermissionRepository,
)
from app.features.plan_generation.jobs.identity import get_worker_id


def migration(name="v1197_source_permissions"):
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parents(conn):
    for sql in (
        "CREATE TABLE clinics (id integer PRIMARY KEY)",
        "CREATE TABLE users (id integer PRIMARY KEY, role varchar(30), is_active boolean)",
        "CREATE TABLE patients (id integer PRIMARY KEY, clinic_id integer, source_permission_erased_at timestamp with time zone)",
        "CREATE TABLE plan_generation_jobs (id varchar(36) PRIMARY KEY,doctor_id integer,patient_id integer,clinic_id integer,edit_count integer,status varchar(30),worker_id varchar(64),attempt_count integer,heartbeat_at timestamp with time zone)",
        "INSERT INTO clinics VALUES (1),(2)",
        "INSERT INTO users VALUES (1,'admin',TRUE),(2,'doctor',TRUE),(3,'clinic_admin',TRUE),(4,'doctor',TRUE),(5,'admin',FALSE)",
        "INSERT INTO patients (id,clinic_id) VALUES (10,1),(20,2)",
        "INSERT INTO plan_generation_jobs VALUES ('job-1',2,10,1,0,'succeeded',NULL,1,NULL),('job-2',4,20,2,0,'succeeded',NULL,1,NULL)",
    ):
        conn.execute(text(sql))


def proposal(layer, clinic=None):
    now = datetime.now(timezone.utc)
    return PermissionDraft(
        layer=layer,
        scope=GrantScope(
            source_id="source",
            dataset_id="dataset",
            context=UsageContext(clinic_id=clinic),
            **(
                dict(
                    resource_id="record",
                    resource_version="1",
                    source_uri_sha256="a" * 64,
                    content_sha256="b" * 64,
                )
                if layer == "resource"
                else {}
            ),
        ),
        state="approved",
        valid_from=now - timedelta(days=1),
        expires_at=now + timedelta(days=1),
        permissions=tuple(ActionPermission(action=a, effect="allow") for a in PermissionAction),
        obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan"})),
        authority_basis="reviewed_terms",
        evidence_reference="protected-review-reference",
        evidence_sha256="c" * 64,
        reason_reference="controlled-review-reason",
    )


def use(clinic=1):
    return PermissionRequest(
        source_id="source",
        dataset_id="dataset",
        resource_id="record",
        resource_version="1",
        source_uri_sha256="a" * 64,
        content_sha256="b" * 64,
        actions=frozenset({PermissionAction.STORAGE}),
        use_scope="plan",
        context=UsageContext(
            clinic_id=clinic, patient_id=clinic * 10, job_id=f"job-{clinic}", plan_revision=0
        ),
    )


@contextmanager
def identity(actor, clinic=1):
    a = set_current_user(actor)
    c = set_current_clinic(clinic)
    try:
        yield
    finally:
        reset_current_user(a)
        reset_current_clinic(c)


def issue_pair(repo, clinic=None):
    grants = []
    for layer in ("source", "resource"):
        draft = proposal(layer, clinic)
        # Explicit private grant can be backed by a public resource.
        resource_scope = draft.scope.model_copy(update={"context": UsageContext()})
        row = repo.create_resource(resource_scope, public=True)
        grants.append(repo.issue(row.id, draft))
    return grants


def test_sqlite_migration_has_no_grants_and_empty_chain_round_trips():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        parents(conn)
        with Operations.context(MigrationContext.configure(conn)):
            migration().upgrade()
            for table in TABLES:
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
            migration().downgrade()
            assert set(inspect(conn).get_table_names()) == {
                "clinics",
                "users",
                "patients",
                "plan_generation_jobs",
            }
            migration().upgrade()
    engine.dispose()


def _migration_owner(schema: str) -> str:
    """The non-bypass migration owner made for this test (it was the deployment's myrehabadmin)."""
    return schema + "_mo"


@pytest.fixture
def pg():
    # F-07: TEST_DATABASE_URL (the one variable the gate exports), and a restricted runtime role
    # made for this test (NOSUPERUSER NOBYPASSRLS, dropped after): it read
    # SOURCE_PERMISSION_TEST_DATABASE_URL and defaulted to the preview deployment's role.
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires PostgreSQL (TEST_DATABASE_URL)")
    engine = create_engine(url, pool_size=4, max_overflow=0)
    schema = "permission_test_" + uuid4().hex
    role = schema + "_rt"
    assert re.fullmatch(r"[a-z][a-z0-9_]*", role)
    with engine.begin() as conn:
        for made in (role, _migration_owner(schema)):
            conn.execute(text(f"CREATE ROLE {made} NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"))
    with engine.begin() as conn:
        name = conn.execute(text("SELECT current_database()")).scalar_one()
        assert "test" in name, "Only a test database allowed"
        flags = conn.execute(
            text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=:role"), {"role": role}
        ).one()
        assert flags == (False, False), "A real restricted runtime role is required"
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        parents(conn)
        with Operations.context(MigrationContext.configure(conn)):
            migration().upgrade()
            migration().downgrade()
            migration().upgrade()
            # Exercise current runtime repositories against their current schema.
            # Keep the historical round-trip above and the empty authority registry:
            # install real v1210 DDL only, without seeding owner-approved grants.
            migration("v1210_owner_approved_sources")._schema_upgrade()
        conn.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {role}"))
        conn.execute(
            text(
                f"GRANT SELECT,INSERT,UPDATE,DELETE,TRUNCATE ON ALL TABLES IN SCHEMA {schema} TO {role}"
            )
        )
        restrict_source_permission_privileges(conn)

    @contextmanager
    def session(*, runtime=True):
        with engine.connect() as conn:
            tx = conn.begin()
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            if runtime:
                conn.execute(text(f"SET LOCAL ROLE {role}"))
            try:
                with Session(bind=conn, expire_on_commit=False) as db:
                    yield db, SourcePermissionRepository(db)
                    db.flush()
                tx.commit()
            except BaseException:
                tx.rollback()
                raise

    try:
        yield engine, schema, role, session
    finally:
        # Exact generated schema; never a caller-supplied or clinical schema.
        assert re.fullmatch(r"permission_test_[0-9a-f]{32}", schema)
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            for made in (role, _migration_owner(schema)):
                conn.execute(text(f"DROP OWNED BY {made}"))
                conn.execute(text(f"DROP ROLE {made}"))
        engine.dispose()


def test_pg_real_runtime_admin_and_doctor_records_private_authority(pg):
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        grants = issue_pair(repo, clinic=1)
    with identity(2), session() as (db, repo):
        row = repo.record_usage(use(), operation_key="storage")
        assert row.actor_id == 2
        assert db.execute(text("SELECT count(*) FROM source_permission_dependencies")).scalar() == 2
    with identity(4, 2), session() as (db, repo):
        with pytest.raises(PermissionAuthorityError, match="permission_missing"):
            repo.record_usage(use(2), operation_key="other-clinic")
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar() == 0
    with identity(1), session() as (_, repo):
        repo.revoke(grants[1].grant_id, expected_revision=1, reason_reference="withdrawn")
    with identity(2), session() as (db, repo):
        with pytest.raises(PermissionAuthorityError, match="revoked"):
            repo.record_usage(use(), operation_key="storage")
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar() == 1


@pytest.mark.parametrize("actor", [None, 2, 3, 5, 999])
def test_pg_bypass_or_non_admin_is_not_grant_authority(pg, actor):
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        issue_pair(repo)
    with identity(actor), session() as (db, repo):
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        with pytest.raises(PermissionAuthorityError):
            repo.create_resource(proposal("source").scope, public=True)
        # No consumer job was resolved; even public authority requires a principal.
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar() == 0
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.execute(
                    text(
                        "INSERT INTO source_permission_resources (id,scope_key,source_id,dataset_id,created_by,created_at) VALUES ('bad','public','source','dataset',1,now())"
                    )
                )


def test_pg_append_only_guards_survive_broad_runtime_grants_and_scope_is_fixed(pg):
    _, schema, role, session = pg
    with identity(1), session() as (_, repo):
        issue_pair(repo, 1)
    with session(runtime=False) as (db, _):
        db.execute(text(f"GRANT UPDATE,DELETE ON ALL TABLES IN SCHEMA {schema} TO {role}"))
    with identity(1), session() as (db, repo):
        repo._admin()
        for sql in (
            "UPDATE source_permission_grants SET clinic_id=2,scope_key='clinic:2'",
            "UPDATE source_permission_grants SET current_revision=current_revision+2",
        ):
            with pytest.raises(DBAPIError):
                with db.begin_nested():
                    db.execute(text(sql))
        # RLS has no history UPDATE/DELETE policy: broad grants still affect no rows.
        assert (
            db.execute(text("UPDATE source_permission_resources SET dataset_id='changed'")).rowcount
            == 0
        )
        assert db.execute(text("DELETE FROM source_permission_events")).rowcount == 0
    with session(runtime=False) as (db, _):
        # Even a privileged maintenance writer cannot rewrite immutable history.
        for sql in (
            "UPDATE source_permission_revisions SET snapshot='{}'",
            "DELETE FROM source_permission_events",
        ):
            with pytest.raises(DBAPIError):
                with db.begin_nested():
                    db.execute(text(sql))
        with Operations.context(MigrationContext.configure(db.connection())):
            with pytest.raises(RuntimeError, match="history must be preserved"):
                migration().downgrade()
        restrict_source_permission_privileges(db.connection())
        for table in TABLES:
            assert not db.execute(
                text("SELECT has_table_privilege(:role,:table,'TRUNCATE')"),
                {"role": role, "table": table},
            ).scalar()
            assert not db.execute(
                text("SELECT has_table_privilege(:role,:table,'DELETE')"),
                {"role": role, "table": table},
            ).scalar()


def test_pg_current_worker_needs_live_attempt_and_never_admin(pg):
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        issue_pair(repo, 1)
    with session(runtime=False) as (db, _):
        db.execute(
            text(
                "UPDATE plan_generation_jobs SET status='running',worker_id=:worker,attempt_count=2,heartbeat_at=clock_timestamp() WHERE id='job-1'"
            ),
            {"worker": get_worker_id()},
        )
    with identity(None), session() as (db, repo):
        receipt = repo.record_usage(use(), operation_key="worker", worker_attempt=2)
        assert receipt.worker_attempt == 2 and receipt.actor_id is None
    with session(runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET attempt_count=3 WHERE id='job-1'"))
    with identity(None), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError, match="claim"):
            repo.record_usage(use(), operation_key="lost", worker_attempt=2)


def test_pg_revocation_barrier_prevents_stale_receipt_after_wait(pg):
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        grant = issue_pair(repo)[1]
    waiting = Event()
    reader_pid = []

    def use_after_barrier():
        with identity(2), session() as (db, repo):
            reader_pid.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            waiting.set()
            with pytest.raises(PermissionAuthorityError, match="revoked"):
                repo.record_usage(use(), operation_key="racing-use")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with identity(1), session() as (db, repo):
            repo.revoke(grant.grant_id, expected_revision=1, reason_reference="withdrawn")
            future = executor.submit(use_after_barrier)
            assert waiting.wait(5)
            assert_advisory_wait(db, reader_pid[0], future)
        future.result(timeout=10)
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar() == 0


def test_pg_new_deny_grant_cannot_be_omitted_by_inflight_snapshot(pg):
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        issue_pair(repo)
    started = Event()
    reader_pid = []

    def consumer():
        with identity(2), session() as (db, repo):
            reader_pid.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            started.set()
            with pytest.raises(PermissionAuthorityError):
                repo.record_usage(use(), operation_key="denial-race")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with identity(1), session() as (db, repo):
            denied = proposal("resource").model_copy(
                update={
                    "permissions": (
                        ActionPermission(action=PermissionAction.STORAGE, effect="deny"),
                    )
                }
            )
            resource = repo.create_resource(denied.scope, public=True)
            repo.issue(resource.id, denied)
            future = executor.submit(consumer)
            assert started.wait(5)
            assert_advisory_wait(db, reader_pid[0], future)
        future.result(timeout=10)


def assert_advisory_wait(db, reader_pid, future):
    """Observe actual lock contention; scheduling an unfinished thread is not proof."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        waiting = db.execute(
            text("""SELECT EXISTS (SELECT 1 FROM pg_locks
            WHERE pid=:pid AND locktype='advisory' AND NOT granted)"""),
            {"pid": reader_pid},
        ).scalar()
        if waiting:
            return
        assert not future.done(), "Consumer bypassed the held permission barrier"
        time.sleep(0.01)
    pytest.fail("Consumer never waited for the held permission barrier")


def test_pg_downgrade_owner_cannot_mistake_rls_hidden_history_for_empty(pg):
    _, schema, _, session = pg
    owner = _migration_owner(schema)
    assert re.fullmatch(r"[a-z][a-z0-9_]*", owner)
    with identity(1), session() as (_, repo):
        issue_pair(repo, 1)
    with session(runtime=False) as (db, _):
        assert db.execute(
            text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=:role"), {"role": owner}
        ).one() == (False, False)
        db.execute(text(f"GRANT USAGE,CREATE ON SCHEMA {schema} TO {owner}"))
        for table in ("clinics", "users", "patients", "plan_generation_jobs", *TABLES):
            db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
        for func in ("guard_source_permission_history", "guard_source_permission_head"):
            db.execute(text(f"ALTER FUNCTION {func}() OWNER TO {owner}"))
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        db.execute(text("SELECT set_config('app.source_permission_actor','',true)"))
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar() == 0
        # Always roll back the attempted downgrade, including the red version.
        savepoint = db.begin_nested()
        try:
            with Operations.context(MigrationContext.configure(db.connection())):
                with pytest.raises(RuntimeError, match="history must be preserved"):
                    migration().downgrade()
        finally:
            savepoint.rollback()
        assert db.execute(
            text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid='source_permission_resources'::regclass"
            )
        ).scalar()
        db.execute(text("RESET ROLE"))
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar() == 2


@pytest.mark.parametrize("as_owner", [False, True])
def test_pg_public_grants_cannot_restore_effective_runtime_writes(pg, as_owner):
    _, schema, role, session = pg
    with session(runtime=False) as (db, _):
        if as_owner:
            owner = _migration_owner(schema)
            assert re.fullmatch(r"[a-z][a-z0-9_]*", owner)
            db.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {owner}"))
            for table in TABLES:
                db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
            db.execute(text(f"SET LOCAL ROLE {owner}"))
        for table in TABLES:
            db.execute(text(f"GRANT UPDATE,DELETE,TRUNCATE ON {table} TO PUBLIC"))
        restrict_source_permission_privileges(db.connection())
        for table in TABLES:
            for privilege in ("DELETE", "TRUNCATE"):
                assert not db.execute(
                    text("SELECT has_table_privilege(:role,:table,:privilege)"),
                    {"role": role, "table": table, "privilege": privilege},
                ).scalar()


def test_pg_empty_chain_round_trips_as_non_bypass_migration_owner(pg):
    _, schema, _, session = pg
    owner = _migration_owner(schema)
    assert re.fullmatch(r"[a-z][a-z0-9_]*", owner)
    with session(runtime=False) as (db, _):
        assert db.execute(
            text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=:role"), {"role": owner}
        ).one() == (False, False)
        db.execute(text(f"GRANT USAGE,CREATE ON SCHEMA {schema} TO {owner}"))
        for table in ("clinics", "users", "patients", "plan_generation_jobs", *TABLES):
            db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
        for func in ("guard_source_permission_history", "guard_source_permission_head"):
            db.execute(text(f"ALTER FUNCTION {func}() OWNER TO {owner}"))
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        with Operations.context(MigrationContext.configure(db.connection())):
            migration().downgrade()
            migration().upgrade()
        assert set(inspect(db.connection()).get_table_names()) >= set(TABLES)


def test_pg_inherited_group_grants_are_removed_from_effective_privileges(pg):
    _, _, _, session = pg
    suffix = uuid4().hex
    group = "permission_group_" + suffix
    member = "permission_member_" + suffix
    with session(runtime=False) as (db, _):
        savepoint = db.begin_nested()
        try:
            db.execute(text(f"CREATE ROLE {group} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
            db.execute(text(f"CREATE ROLE {member} NOLOGIN NOSUPERUSER NOBYPASSRLS INHERIT"))
            db.execute(text(f"GRANT {group} TO {member}"))
            db.execute(
                text(f"GRANT UPDATE,DELETE,TRUNCATE ON source_permission_resources TO {group}")
            )
            assert db.execute(
                text("SELECT has_table_privilege(:role,'source_permission_resources','TRUNCATE')"),
                {"role": member},
            ).scalar()
            restrict_source_permission_privileges(db.connection())
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not db.execute(
                    text(
                        "SELECT has_table_privilege(:role,'source_permission_resources',:privilege)"
                    ),
                    {"role": member, "privilege": privilege},
                ).scalar()
        finally:
            savepoint.rollback()


def test_pg_missing_identity_cannot_inherit_admin_in_same_transaction(pg):
    _, _, _, session = pg
    with session() as (db, repo):
        with identity(1):
            issue_pair(repo)
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar() == 2
        with identity(None):
            with pytest.raises(PermissionAuthorityError):
                repo.create_resource(proposal("source").scope, public=True)
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar() == 0


def test_pg_repeatable_read_cannot_use_a_snapshot_from_before_the_barrier(pg):
    engine, schema, role, _ = pg
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        with conn.begin():
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            conn.execute(text(f"SET LOCAL ROLE {role}"))
            with identity(2), Session(bind=conn) as db:
                with pytest.raises(PermissionAuthorityError, match="READ COMMITTED"):
                    SourcePermissionRepository(db).record_usage(
                        use(), operation_key="stale-snapshot"
                    )


def test_pg_delegated_public_write_chain_is_revoked_without_losing_reads(pg):
    _, schema, role, session = pg
    delegate = "permission_delegate_" + uuid4().hex
    owner = _migration_owner(schema)
    assert re.fullmatch(r"[a-z][a-z0-9_]*", owner)
    with session(runtime=False) as (db, _):
        savepoint = db.begin_nested()
        try:
            db.execute(text(f"CREATE ROLE {delegate} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
            db.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {delegate},{owner}"))
            for table in TABLES:
                db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
            db.execute(text(f"SET LOCAL ROLE {owner}"))
            db.execute(
                text(
                    f"GRANT SELECT,UPDATE,DELETE,TRUNCATE ON source_permission_resources TO {delegate} WITH GRANT OPTION"
                )
            )
            db.execute(text("RESET ROLE"))
            db.execute(text(f"SET LOCAL ROLE {delegate}"))
            db.execute(
                text("GRANT UPDATE,DELETE,TRUNCATE ON source_permission_resources TO PUBLIC")
            )
            db.execute(text("RESET ROLE"))
            db.execute(text(f"SET LOCAL ROLE {owner}"))
            restrict_source_permission_privileges(db.connection())
            assert db.execute(
                text("SELECT has_table_privilege(:role,'source_permission_resources','SELECT')"),
                {"role": delegate},
            ).scalar()
            for grantee in (role, delegate):
                assert not db.execute(
                    text(
                        "SELECT has_table_privilege(:role,'source_permission_resources','TRUNCATE')"
                    ),
                    {"role": grantee},
                ).scalar()
        finally:
            savepoint.rollback()


def _unrelated_pg(repo, count):
    for i in range(count):
        proposed = proposal("resource")
        proposed = proposed.model_copy(update={"scope": proposed.scope.model_copy(update={
            "resource_id": f"other-{i}", "content_sha256": f"{i:064x}"})})
        repo.issue(repo.create_resource(proposed.scope, public=True).id, proposed)


@pytest.mark.parametrize("scope", [
    pytest.param({}, id="dataset-wide"),
    pytest.param({"clinic": 1}, id="dataset-wide-in-this-clinic"),
])
def test_pg_a_dataset_wide_denial_issued_while_a_use_waits_is_read_among_unrelated_grants(pg, scope):
    """ROOT PERM-N: a decision reads only the grants that bear on its record; a dataset-wide
    denial committed while the consumer waits at the dataset barrier is still one of them."""
    _, _, _, session = pg
    with identity(1), session() as (_, repo):
        issue_pair(repo)
        _unrelated_pg(repo, 30)
    started = Event()
    reader_pid = []

    def consumer():
        with identity(2), session() as (db, repo):
            reader_pid.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            started.set()
            with pytest.raises(PermissionAuthorityError, match="storage:deny"):
                repo.record_usage(use(), operation_key="dataset-denial-race")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with identity(1), session() as (db, repo):
            denied = proposal("source", scope.get("clinic")).model_copy(update={
                "permissions": (ActionPermission(action=PermissionAction.STORAGE, effect="deny"),),
            })
            resource = repo.create_resource(denied.scope.model_copy(update={"context": UsageContext()}), public=True)
            repo.issue(resource.id, denied)
            future = executor.submit(consumer)
            assert started.wait(5)
            assert_advisory_wait(db, reader_pid[0], future)
        future.result(timeout=10)
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar() == 0


def test_pg_a_decision_reads_a_bounded_number_of_queries_whatever_the_dataset_holds(pg):
    from sqlalchemy import event

    _, _, _, session = pg

    def queries():
        seen = []
        with identity(2), session() as (db, repo):
            engine = db.get_bind().engine
            listener = lambda *args, **kwargs: seen.append(1)  # noqa: E731
            event.listen(engine, "before_cursor_execute", listener)
            try:
                repo.evaluate_plan_use(use())
            finally:
                event.remove(engine, "before_cursor_execute", listener)
        return len(seen)

    with identity(1), session() as (_, repo):
        issue_pair(repo)
    alone = queries()
    with identity(1), session() as (_, repo):
        _unrelated_pg(repo, 60)
    assert queries() == alone
