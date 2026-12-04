"""RLS Stage-1 tests: prove the tenant-isolation policy is (a) non-breaking when
the session variable is unset and (b) actually enforcing when it is set.

Enforcement is verified through a NON-SUPERUSER role, because superusers (and,
without FORCE, table owners) bypass RLS. Production connects as a non-superuser,
so this mirrors the real runtime. Postgres-only; skipped on SQLite (no RLS).
"""
import os

import pytest
from sqlalchemy import create_engine, text, pool

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="RLS is a Postgres-only feature",
    ),
]

from app.db.rls import apply_rls_policies, RLS_TABLES

_APP_ROLE = "rls_app_test_role"
_APP_PW = "rls_app_test_pw"


# The stand-in tables live in a throwaway database (tests/conftest.py
# pg_scratch_database), never in the shared migrated one: the policy installers
# read fixed table names, so the stand-ins must carry the real names, and
# dropping the real tables to make room changed the schema every later test ran on.
_URL = {"value": ""}


@pytest.fixture(scope="module", autouse=True)
def _stand_ins_live_in_a_scratch_database(pg_scratch_database):
    _URL["value"] = pg_scratch_database
    yield


def _admin_url() -> str:
    return _URL["value"]


def _app_url() -> str:
    base = _admin_url()
    # swap the credentials for the non-superuser app role
    after_scheme = base.split("://", 1)[1]
    hostpart = after_scheme.split("@", 1)[1]
    return f"postgresql://{_APP_ROLE}:{_APP_PW}@{hostpart}"


@pytest.fixture
def rls_env():
    """Create the two Stage-1 tables fresh, a non-superuser role with rights,
    seed cross-clinic rows, and apply the RLS policies. Cleaned up after."""
    admin = create_engine(_admin_url(), poolclass=pool.NullPool)
    with admin.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS rehab_plans CASCADE"))
        c.execute(text("DROP TABLE IF EXISTS daily_tasks CASCADE"))
        c.execute(text("CREATE TABLE rehab_plans (id serial primary key, clinic_id int, name text)"))
        c.execute(text("CREATE TABLE daily_tasks (id serial primary key, clinic_id int, label text)"))
        c.execute(text(
            "INSERT INTO rehab_plans (clinic_id,name) "
            "VALUES (1,'c1-plan'),(2,'c2-plan'),(NULL,'legacy')"
        ))
        c.execute(text(
            "INSERT INTO daily_tasks (clinic_id,label) VALUES (1,'c1-task'),(2,'c2-task')"
        ))
    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))
        c.execute(text(f"CREATE ROLE {_APP_ROLE} LOGIN PASSWORD '{_APP_PW}'"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {_APP_ROLE}"))
        c.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {_APP_ROLE}"))
        c.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_APP_ROLE}"))

    apply_rls_policies(admin)

    yield

    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text("DROP TABLE IF EXISTS rehab_plans CASCADE"))
        c.execute(text("DROP TABLE IF EXISTS daily_tasks CASCADE"))
        # reassign/drop any leftovers then the role
        try:
            c.execute(text(f"DROP OWNED BY {_APP_ROLE}"))
        except Exception:
            pass
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))


def test_unset_variable_is_non_breaking(rls_env):
    """No app.clinic_id set -> all rows visible (identical to no RLS)."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        assert c.execute(text("SELECT count(*) FROM rehab_plans")).scalar() == 3
        assert c.execute(text("SELECT count(*) FROM daily_tasks")).scalar() == 2


def test_set_variable_enforces_read_isolation(rls_env):
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        c.execute(text("SET app.clinic_id = '1'"))
        assert [r[0] for r in c.execute(text("SELECT name FROM rehab_plans ORDER BY id"))] == ["c1-plan"]
    with app.connect() as c:
        c.execute(text("SET app.clinic_id = '2'"))
        assert [r[0] for r in c.execute(text("SELECT name FROM rehab_plans ORDER BY id"))] == ["c2-plan"]
        assert [r[0] for r in c.execute(text("SELECT label FROM daily_tasks ORDER BY id"))] == ["c2-task"]


def test_set_variable_enforces_write_isolation(rls_env):
    """With clinic 1 active, inserting a clinic-2 row is rejected by WITH CHECK."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        c.execute(text("SET app.clinic_id = '1'"))
        with pytest.raises(Exception):
            with c.begin():
                c.execute(text("INSERT INTO rehab_plans (clinic_id,name) VALUES (2,'sneaky')"))


def test_apply_is_idempotent(rls_env):
    """Re-applying policies must not error and must cover existing RLS tables.

    The fixture intentionally creates only the Stage-1 RLS tables.
    apply_rls_policies correctly skips absent ORM tables, so this assertion must
    be against the intersection of RLS_TABLES and the tables present in the DB.
    """
    admin = create_engine(_admin_url(), poolclass=pool.NullPool)
    with admin.connect() as c:
        existing = {
            row[0]
            for row in c.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
    expected = set(RLS_TABLES) & existing
    assert expected

    a1 = apply_rls_policies(admin)
    a2 = apply_rls_policies(admin)
    assert set(a1) == set(a2) == expected
