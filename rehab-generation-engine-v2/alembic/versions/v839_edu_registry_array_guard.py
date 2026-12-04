"""v839: Guarantee education_registry ARRAY columns for PG ARRAY operators.

Revision ID: v839_edu_registry_array_guard
Revises: v838_alerts_alert_type_nullable
Create Date: 2026-04-19

Background
----------
Production endpoint GET /api/patient/education was returning HTTP 503 with
``education_registry_array_ops_unsupported``. Root cause: ``EducationEntry``
declares ``conditions_icd10`` and ``phases`` as ``ARRAY(String)``, but in
long-lived deployments the underlying columns landed as TEXT (from a
historical catch-up migration path). SQLAlchemy's ``.overlap()`` operator
raised NotImplementedError when applied to a non-array column.

The endpoint has been patched (2026-04-19) to degrade gracefully to
Python-side filtering when the array operator fails, so this migration is
not required for correctness — it is a performance and contract fix so
PG ARRAY ops work on every deployment.

This migration is strictly additive and idempotent. It:
  1. Detects the current column type via ``information_schema``.
  2. If already ``ARRAY``, no-ops.
  3. If TEXT (or any scalar), converts in-place by splitting on ',' while
     preserving row values.
  4. Leaves non-PostgreSQL dialects untouched (SQLite doesn't have ARRAY).
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "v839_edu_registry_array_guard"
down_revision = "v838_alerts_alert_type_nullable"
branch_labels = None
depends_on = None


def _is_postgresql() -> bool:
    bind = op.get_bind()
    return bool(getattr(getattr(bind, "dialect", None), "name", "") == "postgresql")


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def _column_data_type(table_name: str, column_name: str) -> str | None:
    """Return the information_schema data_type for a column, or None if missing."""
    bind = op.get_bind()
    row = bind.execute(
        sa.text(
            """
            SELECT data_type
            FROM information_schema.columns
            WHERE table_name = :t AND column_name = :c
            """
        ),
        {"t": table_name, "c": column_name},
    ).fetchone()
    return row[0] if row else None


def _ensure_array_column(table_name: str, column_name: str) -> None:
    """Convert a column to text[] if it is currently a scalar type.

    Safe on re-run: if the column is already an array, or doesn't exist,
    the function returns without modifying the schema.
    """
    dtype = _column_data_type(table_name, column_name)
    if dtype is None:
        return  # column missing — leave to the main create-table migration
    if dtype.upper() == "ARRAY":
        return  # already the desired shape

    # PG understands USING clauses; convert comma-separated / JSON-ish values
    # into a text[]. NULL remains NULL. Empty string becomes an empty array.
    using_clause = (
        f"CASE "
        f"WHEN {column_name} IS NULL THEN NULL "
        f"WHEN {column_name} = '' THEN ARRAY[]::text[] "
        f"ELSE string_to_array(regexp_replace({column_name}, '[\\[\\]\"]', '', 'g'), ',') "
        f"END"
    )
    op.execute(
        sa.text(
            f"ALTER TABLE {table_name} "
            f"ALTER COLUMN {column_name} TYPE text[] "
            f"USING {using_clause}"
        )
    )


def upgrade() -> None:
    if not _is_postgresql():
        return
    if not _table_exists("education_registry"):
        return
    _ensure_array_column("education_registry", "conditions_icd10")
    _ensure_array_column("education_registry", "phases")


def downgrade() -> None:
    # Converting array→text loses the set semantics and isn't reversible cleanly.
    # Deliberate no-op so downgrade doesn't destroy data.
    pass
