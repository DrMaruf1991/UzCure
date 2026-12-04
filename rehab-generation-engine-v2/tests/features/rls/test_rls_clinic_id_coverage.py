"""RLS coverage gate — the INVERSE of test_rls_clinic_id_orm_consistency.

That test proves: every RLS-policied table maps its filter column on the ORM.
This test proves the property that actually bounds the tenant-isolation surface:

  Every ORM table that carries a ``clinic_id`` column is EITHER under an RLS
  policy (clinic- or patient-scoped) OR explicitly listed below with a reason.

Why this matters: RLS is a staged, flag-gated rollout (``rls_tenant_isolation``,
off by default, allow-when-unset). When it goes GA, ONLY policied tables are
isolated. A new ``clinic_id`` table added without a policy would silently be
cross-clinic-readable under RLS — a tenant leak that no existing test catches.
This gate freezes the current surface: a new unprotected ``clinic_id`` table
fails here until someone either adds an RLS policy (app/db/rls.py) or records a
deliberate exclusion.

Reads the REAL policies from ``pg_policies`` on the migrated+RLS-applied schema
(conftest PG harness); requires Postgres, skips on SQLite.
"""

import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="RLS coverage gate requires Postgres (pg_policies)",
    ),
]

from sqlalchemy import text

import app.models  # noqa: F401 — registers every ORM model on Base.metadata
from app.db.database import Base, engine
from app.db.rls import RLS_DOCUMENTED_EXCEPTIONS, is_tenant_table

# The canonical list lives in app/db/rls.py and is the SAME object /health
# reads. It used to be duplicated here with a NARROWER table-detection rule
# (`clinic_id` only, versus `clinic_id` OR `patient_id` at runtime), so four
# tables added in the v1073-v1077 range were invisible to this gate while
# production reported them as unaccounted and sat at `status: degraded`.
# Importing both the list and the predicate is what stops that recurring.
KNOWN_UNPROTECTED_CLINIC_ID_TABLES = RLS_DOCUMENTED_EXCEPTIONS


def _policied_tables() -> set[str]:
    with engine.connect() as conn:
        return {
            r[0]
            for r in conn.execute(
                text("SELECT DISTINCT tablename FROM pg_policies WHERE schemaname='public'")
            )
        }


def _clinic_id_orm_tables() -> set[str]:
    return {
        t.name
        for t in Base.metadata.tables.values()
        if is_tenant_table({c.name for c in t.columns})
    }


def test_every_clinic_id_table_is_policied_or_documented():
    policied = _policied_tables()
    unprotected = _clinic_id_orm_tables() - policied
    unaccounted = sorted(unprotected - set(KNOWN_UNPROTECTED_CLINIC_ID_TABLES))
    assert not unaccounted, (
        "Tenant-isolation surface grew: these ORM tables are tenant-scoped (clinic_id or patient_id) but have NO "
        "RLS policy and are NOT documented. Under RLS they would be cross-clinic-readable. "
        "Either add an RLS policy (app/db/rls.py: RLS_TABLES / RLS_PATIENT_SCOPED_TABLES) "
        "or, if intentionally cross-clinic, add to KNOWN_UNPROTECTED_CLINIC_ID_TABLES with a "
        f"reason. Unaccounted: {unaccounted}"
    )


def test_no_stale_exclusions():
    # If a documented-unprotected table has SINCE gained an RLS policy (a later
    # stage protected it), it must be removed from the exclusion list so the list
    # keeps reflecting the real gap.
    policied = _policied_tables()
    stale = sorted(set(KNOWN_UNPROTECTED_CLINIC_ID_TABLES) & policied)
    assert not stale, (
        "These are now RLS-policied — remove them from KNOWN_UNPROTECTED_CLINIC_ID_TABLES "
        f"(they are no longer a coverage gap): {stale}"
    )


def test_exclusion_list_has_no_phantoms():
    """Every documented exclusion must name a table that still exists.

    Checks EXISTENCE, not "currently carries a tenant column". The list is
    shared with /health, which inspects the real migrated database, and a table
    can be tenant-scoped there via a column this ORM does not declare:
    `users.clinic_id` and `users.active_clinic_id` are added by migration v712
    but are absent from the User model, so production counts `users` as a tenant
    table while this suite -- whose schema comes from Base.metadata.create_all,
    not from alembic -- cannot see the column at all.

    Requiring a tenant column here would therefore force the removal of entries
    that production genuinely needs, and /health would immediately report those
    tables as unaccounted again. Existence is what actually guards the property
    this test is for: no typos, no names left behind by a dropped table.
    """
    known = set(Base.metadata.tables)
    phantom = sorted(set(KNOWN_UNPROTECTED_CLINIC_ID_TABLES) - known)
    assert not phantom, (
        "KNOWN_UNPROTECTED_CLINIC_ID_TABLES names tables that do not exist in the "
        f"ORM metadata at all (typo, or the table was dropped): {phantom}"
    )
