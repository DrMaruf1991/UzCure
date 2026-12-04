"""v940: versioning columns on medication_rules + safety_rules.

Stage J admin oracle endpoints must record every edit with reason + author.
Existing `version` column on safety_rules is a string ("1.0.0") — leave it,
add a numeric `revision` (auto-increment per id) plus `previous_revision_id`
for chain-of-edits, `change_reason`, and `updated_by` (FK users.id).

Revision ID: v940_medication_rules_versioning
Revises: v939_drug_rules_i18n
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v940_medication_rules_versioning"
down_revision = "v939_drug_rules_i18n"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for tbl in ("medication_rules", "safety_rules"):
        op.add_column(
            tbl, sa.Column("revision", sa.Integer(), nullable=False, server_default="1")
        )
        op.add_column(tbl, sa.Column("previous_revision_id", sa.Integer(), nullable=True))
        op.add_column(tbl, sa.Column("change_reason", sa.Text(), nullable=True))
        op.add_column(tbl, sa.Column("updated_by", sa.Integer(), nullable=True))
        op.create_foreign_key(
            f"{tbl}_updated_by_fkey",
            tbl,
            "users",
            ["updated_by"],
            ["id"],
            ondelete="SET NULL",
        )
        # Self-FK for previous_revision_id
        op.create_foreign_key(
            f"{tbl}_previous_revision_id_fkey",
            tbl,
            tbl,
            ["previous_revision_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    for tbl in ("medication_rules", "safety_rules"):
        op.drop_constraint(f"{tbl}_previous_revision_id_fkey", tbl, type_="foreignkey")
        op.drop_constraint(f"{tbl}_updated_by_fkey", tbl, type_="foreignkey")
        op.drop_column(tbl, "updated_by")
        op.drop_column(tbl, "change_reason")
        op.drop_column(tbl, "previous_revision_id")
        op.drop_column(tbl, "revision")
