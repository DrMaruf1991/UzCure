"""Actual ordinary-owner erasure, restoration and cross-patient isolation."""

import os
import re
import importlib.util
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import pytest
from sqlalchemy import text
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.source_permission_rls import TABLES
from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.services.source_permission_erasure import erase_on_connection, PermissionErasureError
from tests.migrations.test_v1197_source_permissions import pg as _pg_fixture, identity, issue_pair, proposal, use, assert_advisory_wait

pg = _pg_fixture


def prepare(pg):
    _, schema, _, session = pg
    owner = os.getenv("SOURCE_PERMISSION_TEST_MIGRATION_ROLE", "myrehabadmin")
    assert re.fullmatch(r"[a-z][a-z0-9_]*", owner)
    with session(runtime=False) as (db, _):
        db.execute(text("ALTER TABLE patients ADD COLUMN user_id integer"))
        db.execute(text("UPDATE patients SET user_id=CASE id WHEN 10 THEN 9 ELSE 8 END"))
        db.execute(text("INSERT INTO users VALUES (9,'patient',true),(8,'patient',true)"))
    with identity(1), session() as (_, repo):
        public = issue_pair(repo)
        private = []
        for layer in ("source", "resource"):
            original = proposal(layer, 1)
            scoped = original.model_copy(update={"scope": original.scope.model_copy(update={
                "context": UsageContext(clinic_id=1,patient_id=10,job_id="job-1",plan_revision=0)
            })})
            resource = repo.create_resource(scoped.scope.model_copy(update={"context": UsageContext(clinic_id=1)}), public=False)
            private.append(repo.issue(resource.id, scoped))
        original = proposal("source", 1)
        scoped = original.model_copy(update={"scope": original.scope.model_copy(update={
            "context": UsageContext(clinic_id=1,job_id="job-1",plan_revision=0)
        })})
        resource = repo.create_resource(scoped.scope.model_copy(update={"context": UsageContext(clinic_id=1)}), public=False)
        private.append(repo.issue(resource.id, scoped))
    with identity(2), session() as (_, repo):
        repo.record_usage(use(), operation_key="patient-one")
    with identity(4,2), session() as (_, repo):
        repo.record_usage(use(2), operation_key="patient-two")
    with session(runtime=False) as (db, _):
        db.execute(text(f"GRANT USAGE,CREATE ON SCHEMA {schema} TO {owner}"))
        for table in ("clinics","users","patients","plan_generation_jobs", *TABLES):
            db.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
        for function in ("guard_source_permission_history","guard_source_permission_head"):
            db.execute(text(f"ALTER FUNCTION {function}() OWNER TO {owner}"))
        db.execute(text("ALTER TABLE patients ENABLE ROW LEVEL SECURITY"))
        db.execute(text("ALTER TABLE patients FORCE ROW LEVEL SECURITY"))
        db.execute(text("CREATE POLICY no_unscoped_erasure_read ON patients USING(current_setting('app.bypass_rls',true)='on')"))
        db.execute(text("ALTER TABLE plan_generation_jobs ENABLE ROW LEVEL SECURITY"))
        db.execute(text("ALTER TABLE plan_generation_jobs FORCE ROW LEVEL SECURITY"))
        db.execute(text("CREATE POLICY no_unscoped_erasure_job_read ON plan_generation_jobs USING(current_setting('app.bypass_rls',true)='on')"))
    return owner, public, private


def assert_guards(db):
    for table in ("patients", "plan_generation_jobs", *TABLES):
        assert db.execute(text("SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:table)"), {"table":table}).scalar_one()
    assert db.execute(text("SELECT count(*) FROM pg_trigger WHERE tgrelid IN (" +
        ",".join(f"'{table}'::regclass" for table in TABLES) +
        ") AND tgname='permission_history_immutable' AND tgenabled='O'" )).scalar_one() == 6


def test_erasure_removes_only_patient_usage_and_patient_or_job_scoped_history(pg):
    owner, public, private = prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        db.execute(text("SELECT set_config('app.bypass_rls','off',true)"))
        counts = erase_on_connection(db.connection(),10,9,1)
        assert counts["source_permission_usage"] == 1
        assert counts["source_permission_grants"] == 3
        assert_guards(db)
        assert db.execute(text("SELECT current_setting('app.bypass_rls',true)")).scalar_one() == "off"
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT patient_id FROM source_permission_usage")).scalars().all() == [20]
        assert db.execute(text("SELECT count(*) FROM source_permission_dependencies")).scalar_one() == 2
        assert set(db.execute(text("SELECT id FROM source_permission_grants")).scalars()) == {g.grant_id for g in public}
        assert db.execute(text("SELECT source_permission_erased_at FROM patients WHERE id=10")).scalar_one() is not None
        assert db.execute(text("SELECT source_permission_erased_at FROM patients WHERE id=20")).scalar_one() is None
        assert db.execute(text("SELECT is_active FROM users WHERE id=8")).scalar_one()
        assert db.execute(text("SELECT is_active FROM users WHERE id=9")).scalar_one()
    with identity(2), session() as (_, repo):
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(use(), operation_key="late-after-erasure")


def test_runtime_cannot_invoke_owner_erasure_even_with_patient_identifiers(pg):
    prepare(pg)
    _, _, _, session = pg
    with session() as (db, _):
        with pytest.raises(PermissionErasureError, match="maintenance owner"):
            erase_on_connection(db.connection(),10,9,1)
        assert_guards(db)


@pytest.mark.parametrize("user,clinic", [(8,1),(9,2)])
def test_erasure_rejects_foreign_enrollment_and_rolls_back_ddl(pg,user,clinic):
    owner, _, _ = prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        with pytest.raises(PermissionErasureError, match="enrollment"):
            erase_on_connection(db.connection(),10,user,clinic)
        assert_guards(db)
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 2
        assert db.execute(text("SELECT source_permission_erased_at FROM patients WHERE id=10")).scalar_one() is None


def test_failure_after_usage_delete_restores_rows_marker_and_protections(pg,monkeypatch):
    owner, _, _ = prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        connection = db.connection()
        execute = connection.execute
        def fail_event_delete(statement, *args, **kwargs):
            if "DELETE FROM source_permission_events" in str(statement):
                raise RuntimeError("controlled storage failure")
            return execute(statement,*args,**kwargs)
        monkeypatch.setattr(connection,"execute",fail_event_delete)
        with pytest.raises(RuntimeError,match="controlled storage failure"):
            erase_on_connection(connection,10,9,1)
        monkeypatch.setattr(connection,"execute",execute)
        assert_guards(db)
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 2
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar_one() == 5
        assert db.execute(text("SELECT source_permission_erased_at FROM patients WHERE id=10")).scalar_one() is None


def erasure_migration():
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1198_permission_erasure_fence.py"
    spec = importlib.util.spec_from_file_location("erasure_migration_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("recorded", [False, True])
def test_ordinary_owner_downgrade_preserves_recorded_erasure_fences(pg, recorded):
    owner, _, _ = prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        if recorded:
            db.execute(text("UPDATE patients SET source_permission_erased_at=now() WHERE id=10"))
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        assert db.execute(text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")).one() == (False, False)
        assert db.execute(text("SELECT count(*) FROM patients")).scalar_one() == 0
        with Operations.context(MigrationContext.configure(db.connection())):
            if recorded:
                with pytest.raises(RuntimeError, match="recorded patient erasure fences"):
                    erasure_migration().downgrade()
            else:
                erasure_migration().downgrade()
                erasure_migration().upgrade()
        assert_guards(db)
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        marker = db.execute(text("SELECT source_permission_erased_at FROM patients WHERE id=10")).scalar_one()
        assert (marker is not None) == recorded


def test_delayed_receipt_waits_for_actual_patient_erasure_then_is_refused(pg):
    owner, _, _ = prepare(pg)
    _, _, _, session = pg
    waiting = Event()
    reader_pid = []

    def delayed_receipt():
        with identity(2), session() as (db, repo):
            # Clinical fixture permits the explicitly trusted clinical marker;
            # permission INSERT still independently requires current identity.
            db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
            reader_pid.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            waiting.set()
            with pytest.raises(PermissionAuthorityError, match="erased"):
                repo.record_usage(use(), operation_key="delayed-after-erasure")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with session(runtime=False) as (db, _):
            db.execute(text(f"SET LOCAL ROLE {owner}"))
            erase_on_connection(db.connection(),10,9,1)
            future = executor.submit(delayed_receipt)
            assert waiting.wait(5)
            assert_advisory_wait(db, reader_pid[0], future)
        future.result(timeout=10)
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT count(*) FROM source_permission_usage WHERE patient_id=10")).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM source_permission_usage WHERE patient_id=20")).scalar_one() == 1


@pytest.mark.parametrize("field,value", [("clinic_id","2"),("patient_id","20"),("job_id",'"job-2"')])
def test_conflicting_historical_scope_never_erases_foreign_authority(pg, field, value):
    owner, _, private = prepare(pg)
    _, _, _, session = pg
    with session(runtime=False) as (db, _):
        # Simulate legacy/corrupted history using the fixture superuser only;
        # runtime callers remain unable to rewrite immutable snapshots.
        db.execute(text("ALTER TABLE source_permission_revisions DISABLE TRIGGER permission_history_immutable"))
        db.execute(text("UPDATE source_permission_revisions SET snapshot=jsonb_set(snapshot::jsonb,"
                        "CAST(:path AS text[]),CAST(:value AS jsonb)) WHERE grant_id=:grant"),
                   {"path": "{scope,context,"+field+"}","value":value,"grant":private[0].grant_id})
        db.execute(text("ALTER TABLE source_permission_revisions ENABLE TRIGGER permission_history_immutable"))
    with session(runtime=False) as (db, _):
        db.execute(text(f"SET LOCAL ROLE {owner}"))
        with pytest.raises(PermissionErasureError,match="scope changed"):
            erase_on_connection(db.connection(),10,9,1)
        assert_guards(db)
    with session(runtime=False) as (db, _):
        assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 2
        assert db.execute(text("SELECT count(*) FROM source_permission_grants")).scalar_one() == 5
        assert db.execute(text("SELECT source_permission_erased_at FROM patients WHERE id=10")).scalar_one() is None


def test_erasure_does_not_require_table_ddl_behind_an_open_clinical_reader(pg):
    owner, _, _ = prepare(pg)
    _, _, _, session = pg

    def erase():
        with session(runtime=False) as (db, _):
            db.execute(text(f"SET LOCAL ROLE {owner}"))
            return erase_on_connection(db.connection(),10,9,1)

    with ThreadPoolExecutor(max_workers=1) as executor:
        # Patient media authorization already SELECTs patients before its
        # permission barrier. Hold that exact ACCESS SHARE lock as a reader.
        with session(runtime=False) as (db, _):
            assert db.execute(text("SELECT id FROM patients WHERE id=10")).scalar_one() == 10
            future = executor.submit(erase)
            assert future.result(timeout=5)["source_permission_usage"] == 1


def test_cross_patient_use_revocation_and_erasure_have_no_table_lock_cycle(pg):
    owner, grants, _ = prepare(pg)
    _, _, _, session = pg
    dataset_held, admin_read, resume_use, owner_started = (Event() for _ in range(4))
    admin_pid, owner_pid = [], []

    def consumer():
        with identity(4,2), session() as (db, repo):
            db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
            original = repo._lock_dataset
            def hold_dataset(*args):
                original(*args)
                dataset_held.set()
                assert resume_use.wait(10)
            repo._lock_dataset = hold_dataset
            repo.record_usage(use(2),operation_key="other-patient-concurrent")

    def revoker():
        with identity(1), session() as (db, repo):
            admin_pid.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            original = repo._lock_dataset
            def after_permission_read(*args):
                admin_read.set()
                original(*args)
            repo._lock_dataset = after_permission_read
            repo.revoke(grants[1].grant_id,expected_revision=1,reason_reference="concurrent-withdrawal")

    def eraser():
        with session(runtime=False) as (db, _):
            db.execute(text(f"SET LOCAL ROLE {owner}"))
            owner_pid.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            owner_started.set()
            erase_on_connection(db.connection(),10,9,1)

    with ThreadPoolExecutor(max_workers=3) as executor:
        use_future = executor.submit(consumer)
        try:
            assert dataset_held.wait(5)
            revoke_future = executor.submit(revoker)
            assert admin_read.wait(5)
            with session(runtime=False) as (db, _):
                assert_advisory_wait(db,admin_pid[0],revoke_future)
            erase_future = executor.submit(eraser)
            assert owner_started.wait(5)
            with session(runtime=False) as (db, _):
                deadline = time.monotonic()+5
                while not db.execute(text("SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=:pid AND NOT granted)"),{"pid":owner_pid[0]}).scalar_one():
                    assert not erase_future.done()
                    assert time.monotonic()<deadline
                    time.sleep(0.01)
            resume_use.set()
            use_future.result(timeout=10)
            revoke_future.result(timeout=10)
            erase_future.result(timeout=10)
        finally:
            resume_use.set()
