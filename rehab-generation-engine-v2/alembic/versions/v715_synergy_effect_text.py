"""v715: widen comorbidity synergy_effect column to text for seed data.

Revision ID: v715_synergy_effect
Revises: v714_semantic_events
Create Date: 2026-03-17
"""

from alembic import op
import sqlalchemy as sa


revision = "v715_synergy_effect"
down_revision = "v714_semantic_events"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return column_name in {c["name"] for c in _inspector().get_columns(table_name)}


def upgrade() -> None:
    if _has_column("comorbidity_synergy_rules", "synergy_effect"):
        op.alter_column(
            "comorbidity_synergy_rules",
            "synergy_effect",
            existing_type=sa.String(length=50),
            type_=sa.Text(),
            existing_nullable=False,
        )


def downgrade() -> None:
    if _has_column("comorbidity_synergy_rules", "synergy_effect"):
        op.alter_column(
            "comorbidity_synergy_rules",
            "synergy_effect",
            existing_type=sa.Text(),
            type_=sa.String(length=50),
            existing_nullable=False,
        )

