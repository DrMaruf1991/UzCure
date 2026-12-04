"""v930: Drop orphaned legacy tables with no active code references

Revision ID: v930_drop_orphaned_legacy_tables
Revises: v929_add_cost_usd_ai_audit_logs
Create Date: 2026-04-28

Tables dropped:
  - condition_system_maps (plural, 0 rows): superseded by condition_system_map
    (singular). Created by v801_missing_tables; v830 renamed it but only if the
    new-name table didn't exist yet — both ended up coexisting.
  - drug_exercise_interaction_rules (old schema, 10 rows): created by
    v614_plan_gen_fixes with a different column set. The active model
    DrugExerciseInteraction uses drug_exercise_interactions (different schema).
    No application code reads drug_exercise_interaction_rules.
  - users_backup_20260414 (manual DBA backup table, confirmed in prod dump
    backup_20260427_082014.dump): no model, no FK references, no application code.
    Created outside migration chain as a manual safety copy during April 2026
    user schema work. Safe to drop after confirming prod dump is archived.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "v930_drop_orphaned_legacy_tables"
down_revision = "v929_add_cost_usd_ai_audit_logs"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("condition_system_maps"):
        op.drop_table("condition_system_maps")

    if _has_table("drug_exercise_interaction_rules"):
        # Drop indexes first (idempotent — IF EXISTS)
        op.execute("DROP INDEX IF EXISTS idx_dei_atc")
        op.execute("DROP INDEX IF EXISTS idx_dei_drug_class")
        op.drop_table("drug_exercise_interaction_rules")

    if _has_table("users_backup_20260414"):
        op.drop_table("users_backup_20260414")


def downgrade() -> None:
    # Restore empty shells so the migration chain can be reversed.
    # Data is not restored — these tables were orphaned with no active reads.
    op.create_table(
        "condition_system_maps",
        sa.Column("condition_key", sa.String(50), nullable=False),
        sa.Column("body_system", sa.String(50)),
        sa.Column("specialty", sa.String(50)),
    )

    op.create_table(
        "drug_exercise_interaction_rules",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("drug_class", sa.String(100)),
        sa.Column("drug_atc_pattern", sa.String(20)),
        sa.Column("drug_name_pattern", sa.String(100)),
        sa.Column("interaction_type", sa.String(50), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False, server_default="moderate"),
        sa.Column("exercise_impact", sa.Text, nullable=False),
        sa.Column("is_active", sa.Boolean, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
