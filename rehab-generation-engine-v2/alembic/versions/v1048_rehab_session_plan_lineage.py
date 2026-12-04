"""Make rehabilitation-session plan lineage permanent and non-null.

Production contains legacy terminal sessions created before the start endpoint
required a plan. None has a unique evidence-backed plan candidate, so assigning
one would fabricate clinical history. This migration preserves those rows in a
patient-scoped audit quarantine, removes them from the operational table, and
then makes the real invariant enforceable by PostgreSQL.

Revision ID: v1048_rehab_session_plan_lineage
Revises: v1047_patient_referrals
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


revision = "v1048_rehab_session_plan_lineage"
down_revision = "v1047_patient_referrals"
branch_labels = None
depends_on = None

_SOURCE_MIGRATION = revision
_ARCHIVE_REASON = "legacy_missing_plan_lineage"
_RESTRICT_FK = "fk_rehab_sessions_plan_id_rehab_plans"
_ORIGINAL_FK = "rehab_sessions_plan_id_fkey"


def _scalar_int(bind, sql: str) -> int:
    return int(bind.execute(sa.text(sql)).scalar_one())


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.create_table(
        "rehab_session_lineage_archive",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("original_session_id", sa.Integer(), nullable=False, unique=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Deliberately no FK: this quarantine records that the source lineage was
        # absent. A nullable FK here would recreate the misleading operational
        # contract this migration removes.
        sa.Column("original_plan_id", sa.Integer(), nullable=True),
        sa.Column("clinic_id", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("paused_at", sa.DateTime(), nullable=True),
        sa.Column("paused_seconds", sa.Integer(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("archive_reason", sa.String(length=64), nullable=False),
        sa.Column("source_migration", sa.String(length=64), nullable=False),
        sa.Column(
            "archived_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
    )
    op.create_index(
        "ix_rehab_session_lineage_archive_original_session_id",
        "rehab_session_lineage_archive",
        ["original_session_id"],
    )
    op.create_index(
        "ix_rehab_session_lineage_archive_patient_id",
        "rehab_session_lineage_archive",
        ["patient_id"],
    )
    op.create_index(
        "ix_rehab_session_lineage_archive_clinic_id",
        "rehab_session_lineage_archive",
        ["clinic_id"],
    )

    null_total = _scalar_int(
        bind, "SELECT COUNT(*) FROM rehab_sessions WHERE plan_id IS NULL"
    )
    open_without_plan = _scalar_int(
        bind,
        """
        SELECT COUNT(*)
        FROM rehab_sessions
        WHERE plan_id IS NULL AND state IN ('active', 'paused')
        """,
    )
    if open_without_plan:
        raise RuntimeError(
            "Refusing to archive an in-progress rehabilitation session without "
            f"plan lineage ({open_without_plan} row(s)); resolve it clinically first."
        )

    if null_total:
        bind.execute(
            sa.text(
                """
                INSERT INTO rehab_session_lineage_archive (
                    original_session_id,
                    patient_id,
                    original_plan_id,
                    clinic_id,
                    state,
                    started_at,
                    paused_at,
                    paused_seconds,
                    ended_at,
                    stop_reason,
                    created_at,
                    updated_at,
                    archive_reason,
                    source_migration
                )
                SELECT
                    id,
                    patient_id,
                    plan_id,
                    clinic_id,
                    state,
                    started_at,
                    paused_at,
                    paused_seconds,
                    ended_at,
                    stop_reason,
                    created_at,
                    updated_at,
                    :archive_reason,
                    :source_migration
                FROM rehab_sessions
                WHERE plan_id IS NULL
                """
            ),
            {
                "archive_reason": _ARCHIVE_REASON,
                "source_migration": _SOURCE_MIGRATION,
            },
        )
        archived = int(
            bind.execute(
                sa.text(
                    """
                    SELECT COUNT(*)
                    FROM rehab_session_lineage_archive
                    WHERE source_migration = :source_migration
                    """
                ),
                {"source_migration": _SOURCE_MIGRATION},
            ).scalar_one()
        )
        if archived != null_total:
            raise RuntimeError(
                "Session-lineage archive verification failed: "
                f"expected {null_total}, preserved {archived}."
            )
        bind.execute(sa.text("DELETE FROM rehab_sessions WHERE plan_id IS NULL"))

    if _scalar_int(bind, "SELECT COUNT(*) FROM rehab_sessions WHERE plan_id IS NULL"):
        raise RuntimeError("Null rehabilitation-session plan lineage remains after archive.")

    current_fk = bind.execute(
        sa.text(
            """
            SELECT constraint_name
            FROM information_schema.key_column_usage
            WHERE table_schema = current_schema()
              AND table_name = 'rehab_sessions'
              AND column_name = 'plan_id'
            """
        )
    ).scalar_one()
    op.drop_constraint(current_fk, "rehab_sessions", type_="foreignkey")
    op.create_foreign_key(
        _RESTRICT_FK,
        "rehab_sessions",
        "rehab_plans",
        ["plan_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.alter_column(
        "rehab_sessions",
        "plan_id",
        existing_type=sa.Integer(),
        existing_nullable=True,
        nullable=False,
    )

    _frozen_module = _frozen("rls_20261005")
    apply_patient_scoped_rls_policies = _frozen_module.apply_patient_scoped_rls_policies

    apply_patient_scoped_rls_policies(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.alter_column(
        "rehab_sessions",
        "plan_id",
        existing_type=sa.Integer(),
        existing_nullable=False,
        nullable=True,
    )
    op.drop_constraint(_RESTRICT_FK, "rehab_sessions", type_="foreignkey")
    op.create_foreign_key(
        _ORIGINAL_FK,
        "rehab_sessions",
        "rehab_plans",
        ["plan_id"],
        ["id"],
        ondelete="SET NULL",
    )

    collisions = _scalar_int(
        bind,
        """
        SELECT COUNT(*)
        FROM rehab_session_lineage_archive a
        JOIN rehab_sessions s ON s.id = a.original_session_id
        WHERE a.source_migration = 'v1048_rehab_session_plan_lineage'
        """,
    )
    if collisions:
        raise RuntimeError(
            "Cannot restore archived rehabilitation sessions because "
            f"{collisions} original id(s) are already in use."
        )

    bind.execute(
        sa.text(
            """
            INSERT INTO rehab_sessions (
                id,
                patient_id,
                plan_id,
                clinic_id,
                state,
                started_at,
                paused_at,
                paused_seconds,
                ended_at,
                stop_reason,
                created_at,
                updated_at
            )
            SELECT
                original_session_id,
                patient_id,
                original_plan_id,
                clinic_id,
                state,
                started_at,
                paused_at,
                paused_seconds,
                ended_at,
                stop_reason,
                created_at,
                updated_at
            FROM rehab_session_lineage_archive
            WHERE source_migration = :source_migration
            """
        ),
        {"source_migration": _SOURCE_MIGRATION},
    )
    bind.execute(
        sa.text(
            """
            SELECT setval(
                pg_get_serial_sequence('rehab_sessions', 'id'),
                COALESCE((SELECT MAX(id) FROM rehab_sessions), 1),
                EXISTS(SELECT 1 FROM rehab_sessions)
            )
            """
        )
    )
    op.drop_table("rehab_session_lineage_archive")
