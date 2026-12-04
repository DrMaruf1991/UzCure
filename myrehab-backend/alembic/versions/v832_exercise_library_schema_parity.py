"""v832: Align exercise_library schema with plan-generation model.

Revision ID: v832_exercise_schema_parity
Revises: v831_expand_nutrition_refs
Create Date: 2026-04-10
"""

from alembic import op
import sqlalchemy as sa


revision = "v832_exercise_schema_parity"
down_revision = "v831_expand_nutrition_refs"
branch_labels = None
depends_on = None


def _ensure_column(table: str, column: sa.Column) -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if table not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def upgrade() -> None:
    _ensure_column("exercise_library", sa.Column("version", sa.Integer(), nullable=True, server_default="1"))
    _ensure_column("exercise_library", sa.Column("updated_by", sa.String(length=100), nullable=True))
    _ensure_column("exercise_library", sa.Column("change_reason", sa.String(length=500), nullable=True))
    _ensure_column("exercise_library", sa.Column("evidence_pmids", sa.JSON(), nullable=True))
    _ensure_column("exercise_library", sa.Column("icf_codes", sa.JSON(), nullable=True))
    _ensure_column(
        "exercise_library",
        sa.Column("approval_status", sa.String(length=20), nullable=True, server_default="approved"),
    )
    _ensure_column("exercise_library", sa.Column("next_exercise_id", sa.String(length=100), nullable=True))
    _ensure_column("exercise_library", sa.Column("prerequisite_exercise_id", sa.String(length=100), nullable=True))
    _ensure_column("exercise_library", sa.Column("difficulty_rank", sa.Integer(), nullable=True))


def downgrade() -> None:
    # No-op downgrade for safety in mixed environments.
    pass
