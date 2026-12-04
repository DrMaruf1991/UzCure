"""Restore the real schema after the RLS tests that shadow it.

Two modules in this package replace core tables with minimal stand-ins so they
can exercise the PRODUCTION policy application (`apply_rls_policies`,
`apply_patient_scoped_rls_policies`) verbatim rather than a parameterised copy:

    test_rls_cross_clinic_referral.py  drops patients, rehab_plans,
                                       patient_allergies, cross_clinic_access
    test_rls_tenant_isolation.py       drops rehab_plans

That is a legitimate way to test the real code path — those functions read the
module-level table lists, so the tables must carry the real names. What was
missing is putting the schema back.

The stand-in `patients` has three columns (id, clinic_id, user_id) against the
ORM's twenty-five, and `DROP ... CASCADE` takes every dependent table with it. So
once either module ran, every later test touching those tables failed:

    UndefinedColumn: column patients.enrollment_status does not exist

On a full Postgres run that was 85 failures, plus 12 InsufficientPrivilege from
policies left behind on the stand-ins and 4 ForeignKeyViolations from tables the
cascade removed. None of it reproduces on SQLite, which has no row-level
security and skips these modules entirely — so the whole effect was invisible
until the Postgres suite could run at all.

This fixture drops the stand-ins and rebuilds from Base.metadata after each
module in this package, then re-applies the policies conftest applies at session
start, so the next module sees the schema it expects.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

# The tables these modules replace or destroy by cascade.
_SHADOWED = (
    "cross_clinic_access",
    "patient_allergies",
    "rehab_plans",
    "patients",
)


@pytest.fixture(scope="module", autouse=True)
def _restore_real_schema_after_rls_shadowing():
    """Rebuild the real tables after a module that stands in for them."""
    yield

    if (
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", "").lower()
        and "postgresql" not in os.environ.get("DATABASE_URL", "").lower()
    ):
        return  # SQLite: these modules skip, so there is nothing to restore

    from sqlalchemy.schema import AddConstraint

    from app.db.database import Base, engine
    from app.db.rls import (
        apply_patient_scoped_rls_policies,
        apply_recipient_scoped_rls_policies,
        apply_rls_policies,
        drop_all_rls_policies,
    )

    # Policies first: a policy on a stand-in blocks DROP of what it references,
    # and a policy left on a rebuilt table would not match its new definition.
    try:
        drop_all_rls_policies(engine)
    except Exception:
        pass

    with engine.begin() as conn:
        for table in _SHADOWED:
            conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))

    # checkfirst is the default: this recreates the dropped tables themselves
    # and leaves every untouched table alone.
    Base.metadata.create_all(bind=engine)

    # ...but it does NOT restore the foreign keys the cascade took with them.
    # DROP TABLE rehab_plans CASCADE also drops every FK POINTING AT it,
    # including constraints owned by tables that are NOT in _SHADOWED and so
    # survive -- plan_exercises.plan_id -> rehab_plans.id is one. create_all
    # cannot put those back: checkfirst skips plan_exercises because the table
    # still exists, and create_all never ALTERs an existing table. The FK is
    # then absent for the REST OF THE SESSION, and the failure lands wherever
    # something next reads the live catalog -- which was
    # tests/migrations/test_v1039_qa_clinic_isolation.py, a different directory
    # and a passing test in isolation.
    #
    # Restoring by comparison rather than by a list of known-affected tables:
    # the cascade's reach depends on whatever FKs exist at the time, so a list
    # would silently go stale the next time a model gains one.
    with engine.begin() as conn:
        live = {
            (row[0], row[1])
            for row in conn.execute(
                text(
                    """
                    SELECT child.relname, a.attname
                      FROM pg_constraint c
                      JOIN pg_class child ON child.oid = c.conrelid
                      JOIN pg_attribute a ON a.attrelid = c.conrelid
                                         AND a.attnum = c.conkey[1]
                     WHERE c.contype = 'f'
                    """
                )
            )
        }
        for table in Base.metadata.sorted_tables:
            for fk in table.foreign_key_constraints:
                if (table.name, fk.elements[0].parent.name) not in live:
                    conn.execute(AddConstraint(fk))

    try:
        apply_rls_policies(engine)
        apply_patient_scoped_rls_policies(engine)
        apply_recipient_scoped_rls_policies(engine)
    except Exception:
        # Policy re-application is best effort; a failure here must not mask the
        # result of the tests that just ran.
        pass
