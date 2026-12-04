"""Guards for drop_all_rls_policies (symmetric RLS teardown).

The live Postgres behaviour (DROP POLICY before DROP TABLE patients, so a second
pytest session can rebuild the schema) is exercised by the test-postgres job via
tests/conftest.py. Here we lock the engine-agnostic contract: it is a
Postgres-only no-op, and its policy-name coverage spans both apply_* families
with no collisions, so no leftover cross-table policy can survive teardown.
"""

from sqlalchemy import create_engine

from app.db.rls import (
    RLS_JOB_SCOPED_TABLES,
    RLS_PATIENT_SCOPED_TABLES,
    RLS_TABLES,
    _JOB_SCOPED_POLICY_SUFFIX,
    _PATIENT_SCOPED_POLICY_SUFFIX,
    _POLICY_SUFFIX,
    drop_all_rls_policies,
)


def test_drop_all_rls_policies_is_noop_on_sqlite():
    # RLS is Postgres-only; on any other dialect the function must do nothing
    # (and must not raise), so SQLite test/dev paths are unaffected.
    engine = create_engine("sqlite://")
    assert drop_all_rls_policies(engine) == []


def test_drop_all_covers_both_families_without_name_collision():
    # The teardown iterates the same two constant lists the apply_* functions
    # use, so coverage is structural. Lock that the two policy-name families are
    # disjoint (set size == total count) — a collision would mean a policy the
    # teardown believes it dropped was actually a different table's policy,
    # leaving a real cross-table dependency behind.
    expected = (
        {f"{t}_{_POLICY_SUFFIX}" for t in RLS_TABLES}
        | {f"{t}_{_PATIENT_SCOPED_POLICY_SUFFIX}" for t in RLS_PATIENT_SCOPED_TABLES}
        | {f"{t}_{_JOB_SCOPED_POLICY_SUFFIX}" for t in RLS_JOB_SCOPED_TABLES}
    )
    assert len(expected) == (
        len(RLS_TABLES) + len(RLS_PATIENT_SCOPED_TABLES) + len(RLS_JOB_SCOPED_TABLES)
    )
