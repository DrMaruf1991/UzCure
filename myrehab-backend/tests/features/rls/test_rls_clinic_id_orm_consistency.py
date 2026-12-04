"""RLS <-> ORM consistency gate for the tenancy filter column.

The schema-drift gate (tests/migrations/test_schema_drift_gate.py) freezes which
DB columns are intentionally NOT mapped on the ORM (the clinic_id tenancy
denormalization). It does NOT verify the inverse safety property that actually
matters for tenant isolation:

  Every table whose RLS policy filters by its OWN clinic_id MUST map clinic_id
  on its ORM model — otherwise ORM inserts leave clinic_id NULL and, once RLS is
  enforced (app.clinic_id GUC set), those rows become invisible to their own
  clinic (silent tenant data-loss). Symmetrically, every table whose RLS policy
  filters via a patient subquery must map patient_id.

This reads the REAL policies from pg_policies on the migrated+RLS-applied schema
(via the conftest PG harness) and asserts both properties against Base.metadata.
A future migration that adds a clinic_id-filtered RLS table whose model forgets
clinic_id fails here — the exact class of bug the column-freeze gate cannot see.

Requires Postgres (reads pg_policies); skips on SQLite.
"""

import os
import re

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="RLS<->ORM consistency gate requires Postgres (pg_policies)",
    ),
]

from sqlalchemy import text

import app.models  # noqa: F401 — registers every ORM model on Base.metadata
from app.db.database import Base, engine

# A policy qual filtering by the row's own *unqualified* clinic_id, e.g.
#   (... IS NULL) OR (clinic_id = (NULLIF(current_setting('app.clinic_id'...)))::integer)
#
# Do not match a related table's qualified column inside a policy subquery.  In
# particular, the recipient-scoped notification policy contains
# ``p_recipient.clinic_id = current_setting(...)``.  That is deliberately an
# affiliation lookup, not a filter on ``notifications.clinic_id``.  Treating it
# as the latter incorrectly demands a second tenancy authority on the ORM and
# can make it disagree with the recipient/patient relationships the policy
# actually enforces.
_UNQUALIFIED_CLINIC_ID_FILTER = re.compile(
    r"(?<![.\w])clinic_id\s*=\s*\(?NULLIF\(current_setting", re.IGNORECASE
)
# A policy qual filtering via a patient subquery (Stage-3 patient-scoped tables).
_PATIENT_SUBQUERY = re.compile(r"patient_id\s+IN\s*\(\s*SELECT", re.IGNORECASE)


def _policies():
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT tablename, qual FROM pg_policies WHERE schemaname='public'")
        ).fetchall()
    return [(t, q or "") for t, q in rows]


def _orm_columns(table: str) -> set[str]:
    tbl = Base.metadata.tables.get(table)
    return {c.name for c in tbl.columns} if tbl is not None else set()


def _classify():
    clinic_filtered, patient_filtered = set(), set()
    for table, qual in _policies():
        if _PATIENT_SUBQUERY.search(qual):
            patient_filtered.add(table)
        elif _UNQUALIFIED_CLINIC_ID_FILTER.search(qual):
            clinic_filtered.add(table)
    return clinic_filtered, patient_filtered


def test_classifier_does_not_treat_related_clinic_column_as_row_column():
    """Recipient affiliation subqueries are not own-row clinic filters."""
    recipient_qual = (
        "EXISTS (SELECT 1 FROM patients p_recipient "
        "WHERE p_recipient.clinic_id = NULLIF(current_setting('app.clinic_id', true), '')::int)"
    )
    assert not _UNQUALIFIED_CLINIC_ID_FILTER.search(recipient_qual)
    assert _UNQUALIFIED_CLINIC_ID_FILTER.search(
        "clinic_id = NULLIF(current_setting('app.clinic_id', true), '')::int"
    )


def test_clinic_id_rls_tables_map_clinic_id_in_orm():
    clinic_filtered, _ = _classify()
    # Guard against a vacuous pass if the qual format changes and nothing matches.
    assert clinic_filtered, (
        "no clinic_id-filtered RLS policies found — the classifier likely no longer "
        "matches the policy qual format; update _CLINIC_ID_FILTER."
    )
    missing = sorted(t for t in clinic_filtered if "clinic_id" not in _orm_columns(t))
    assert not missing, (
        "Tenant-isolation hole: these tables have an RLS policy that filters by their own "
        "clinic_id, but their ORM model does NOT map clinic_id. ORM inserts will leave "
        "clinic_id NULL and the rows become invisible to their own clinic once RLS is "
        f"enforced. Map clinic_id on the model(s): {missing}"
    )


def test_patient_scoped_rls_tables_map_patient_id_in_orm():
    _, patient_filtered = _classify()
    assert patient_filtered, (
        "no patient-subquery RLS policies found — update _PATIENT_SUBQUERY if the qual "
        "format changed."
    )
    missing = sorted(t for t in patient_filtered if "patient_id" not in _orm_columns(t))
    assert not missing, (
        "These tables have a patient-subquery RLS policy but their ORM model does not map "
        f"patient_id (the column the policy joins on): {missing}"
    )
