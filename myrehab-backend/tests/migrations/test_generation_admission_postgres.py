"""Admission migration/security contract on a newly migrated disposable PostgreSQL."""

import sys

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _run, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires isolated test PostgreSQL")


def test_admission_guard_is_narrow_scoped_and_survives_migration_roundtrip(monkeypatch):
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        role = make_url(url).database + "_api"
        try:
            with engine.begin() as db:
                row = db.execute(
                    text("""
                    SELECT p.prosecdef,p.provolatile,p.proconfig,r.rolsuper OR r.rolbypassrls,
                           has_function_privilege(:role,p.oid,'EXECUTE')
                    FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                    JOIN pg_roles r ON r.oid=p.proowner
                    WHERE n.nspname='public' AND p.proname='check_generation_admission'
                """),
                    {"role": role},
                ).one()
                assert row[0] and row[1] == "v" and row[3] and row[4]
                assert "search_path=pg_catalog, public" in row[2]
                assert (
                    db.execute(
                        text("""
                    SELECT count(*) FROM pg_proc p,
                    LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
                    WHERE p.proname='check_generation_admission' AND a.grantee=0
                      AND a.privilege_type='EXECUTE'
                """)
                    ).scalar()
                    == 0
                )
            with engine.connect() as db:
                assert db.execute(text("SELECT public.generation_admission_configuration(4,2)")).scalar() == "not_configured"
            from app.scripts.configure_generation_admission import main
            with monkeypatch.context() as operator:
                operator.setattr("app.db.database.engine", engine)
                main(["--global-limit", "4", "--clinic-limit", "2"])
            # SET SESSION AUTHORIZATION models the actual restricted principal,
            # unlike SET ROLE which leaves a privileged session_user unchanged.
            with engine.connect() as db:
                db.execute(text('SET SESSION AUTHORIZATION "' + role + '"'))
                db.execute(text("SELECT set_config('app.clinic_id','1',true)"))
                assert (
                    db.execute(text("SELECT public.check_generation_admission(1,4,2)")).scalar()
                    == "available"
                )
                for threshold in (1, 2, 3, 5, 8):
                    clinic_limit = min(2, threshold)
                    assert db.execute(text("SELECT public.check_generation_admission(1,:g,:c)"), {"g":threshold,"c":clinic_limit}).scalar() == "configuration_mismatch"
                assert db.execute(text("SELECT public.generation_admission_configuration(4,2)")).scalar() == "configured"
                assert db.execute(text("SELECT public.generation_admission_configuration(5,2)")).scalar() == "configuration_mismatch"
                db.rollback()
            for statement in (
                "SELECT * FROM generation_operations.admission_config",
                "UPDATE generation_operations.admission_config SET global_limit=999",
                "DELETE FROM generation_operations.admission_config",
            ):
                with engine.connect() as db:
                    db.execute(text('SET SESSION AUTHORIZATION "' + role + '"'))
                    with pytest.raises(DBAPIError) as caught:
                        db.execute(text(statement))
                    assert caught.value.orig.pgcode == "42501"
                    db.rollback()
            for context, target in [(None, 1), ("1", 2)]:
                with engine.connect() as db:
                    db.execute(text('SET SESSION AUTHORIZATION "' + role + '"'))
                    if context:
                        db.execute(
                            text("SELECT set_config('app.clinic_id',:scope,true)"),
                            {"scope": context},
                        )
                    with pytest.raises(DBAPIError) as caught:
                        db.execute(
                            text("SELECT public.check_generation_admission(:clinic,4,2)"),
                            {"clinic": target},
                        )
                    assert caught.value.orig.pgcode == "42501"
                    db.rollback()
            engine.dispose()
            for target in ("v1145_api_rls_context_guard", "head", "head"):
                command = "downgrade" if target.startswith("v1145") else "upgrade"
                result = _run([sys.executable, "-m", "alembic", command, target], url)
                assert result.returncode == 0, result.stdout + result.stderr
                with engine.connect() as db:
                    present = db.execute(
                        text(
                            "SELECT to_regprocedure('public.check_generation_admission(integer,integer,integer)') IS NOT NULL"
                        )
                    ).scalar()
                    assert present == (command == "upgrade")
                    if command == "upgrade":
                        assert db.execute(text("SELECT public.generation_admission_configuration(4,2)")).scalar() == "not_configured"
                    assert (
                        db.execute(text("SELECT count(*) FROM plan_generation_jobs")).scalar() == 0
                    )
        finally:
            engine.dispose()
