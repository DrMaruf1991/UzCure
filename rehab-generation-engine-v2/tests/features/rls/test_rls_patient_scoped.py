"""RLS Stage-3 tests: prove the PATIENT-SCOPED (subquery) policy is (a)
non-breaking when app.clinic_id is unset and (b) actually enforcing when it is
set -- a child row is visible iff its parent belongs to the current clinic.

Runs the EXACT SQL produced by app.db.rls._patient_scoped_policy_sql against
throwaway tables (rls_ps_parent / rls_ps_child) so no real table is touched. The
parent carries the ordinary clinic_id policy too, mirroring how patients is
itself RLS-protected at runtime. Verified through a NON-SUPERUSER role, because
superusers (and, without FORCE, table owners) bypass RLS. Postgres-only.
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

from app.db.rls import _policy_sql, _patient_scoped_policy_sql

_APP_ROLE = "rls_ps_test_role"
_APP_PW = "rls_ps_test_pw"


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
    hostpart = base.split("://", 1)[1].split("@", 1)[1]
    return f"postgresql://{_APP_ROLE}:{_APP_PW}@{hostpart}"


@pytest.fixture
def ps_env():
    """Create throwaway parent/child tables, seed cross-clinic rows, create a
    non-superuser role, and apply the clinic policy (parent) + patient-scoped
    policy (child). Cleaned up after."""
    admin = create_engine(_admin_url(), poolclass=pool.NullPool)
    with admin.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS rls_ps_child CASCADE"))
        c.execute(text("DROP TABLE IF EXISTS rls_ps_parent CASCADE"))
        c.execute(text("CREATE TABLE rls_ps_parent (id serial primary key, clinic_id int)"))
        c.execute(text("CREATE TABLE rls_ps_child (id serial primary key, parent_id int)"))
        # parent 1 -> clinic 1, parent 2 -> clinic 2
        c.execute(text("INSERT INTO rls_ps_parent (id, clinic_id) VALUES (1,1),(2,2)"))
        # one child per parent
        c.execute(text("INSERT INTO rls_ps_child (parent_id) VALUES (1),(2)"))

    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))
        c.execute(text(f"CREATE ROLE {_APP_ROLE} LOGIN PASSWORD '{_APP_PW}'"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {_APP_ROLE}"))
        c.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {_APP_ROLE}"))
        c.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_APP_ROLE}"))

    with admin.begin() as c:
        for stmt in _policy_sql("rls_ps_parent"):
            c.execute(text(stmt))
        for stmt in _patient_scoped_policy_sql(
            "rls_ps_child", fk_column="parent_id", parent_table="rls_ps_parent"
        ):
            c.execute(text(stmt))

    yield

    with admin.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text("DROP TABLE IF EXISTS rls_ps_child CASCADE"))
        c.execute(text("DROP TABLE IF EXISTS rls_ps_parent CASCADE"))
        try:
            c.execute(text(f"DROP OWNED BY {_APP_ROLE}"))
        except Exception:
            pass
        c.execute(text(f"DROP ROLE IF EXISTS {_APP_ROLE}"))


def test_unset_variable_is_non_breaking(ps_env):
    """No app.clinic_id set -> all child rows visible (identical to no RLS)."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        assert c.execute(text("SELECT count(*) FROM rls_ps_child")).scalar() == 2


def test_set_variable_enforces_via_parent_clinic(ps_env):
    """app.clinic_id set -> only children whose parent is in that clinic show."""
    app = create_engine(_app_url(), poolclass=pool.NullPool)
    with app.connect() as c:
        with c.begin():
            c.execute(text("SET LOCAL app.clinic_id = 1"))
            assert c.execute(text("SELECT count(*) FROM rls_ps_child")).scalar() == 1
            assert c.execute(text("SELECT parent_id FROM rls_ps_child")).scalar() == 1
        with c.begin():
            c.execute(text("SET LOCAL app.clinic_id = 2"))
            assert c.execute(text("SELECT parent_id FROM rls_ps_child")).scalar() == 2
        with c.begin():
            c.execute(text("SET LOCAL app.clinic_id = 999"))
            assert c.execute(text("SELECT count(*) FROM rls_ps_child")).scalar() == 0
