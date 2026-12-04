"""11-bug-fix: timeout, RPE floor, safe_fallback_library index

Revision ID: v705_11_bug_fixes
Revises: v704_mesh_is_active
Create Date: 2026-03-04

Changes:
  - Add safe_fallback_library.is_active index (Fortress safe fallback query perf)
  - Add plan_generation_cache index on created_at (timeout debugging)
  - Add rehab_plans.is_fallback column (distinguish AI vs rule-based in DB)
  - No destructive changes; all operations are additive.
"""
from alembic import op
import sqlalchemy as sa

revision = "v705_11_bug_fixes"
down_revision = "v704_mesh_is_active"
branch_labels = None
depends_on = None


def _col_exists(table, column):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return column in [c['name'] for c in inspector.get_columns(table)]


def upgrade():
    # 1. safe_fallback_library performance index (Fortress V7)
    op.create_index(
        "ix_safe_fallback_library_is_active",
        "safe_fallback_library",
        ["is_active"],
        if_not_exists=True,
    )

    # 2. rehab_plans: track which plans are AI-generated vs rule-based fallback
    if not _col_exists("rehab_plans", "is_fallback"):
        op.add_column("rehab_plans", sa.Column("is_fallback", sa.Boolean(), nullable=True, server_default="false"))

    # 3. rehab_plans: record which blueprint drove the plan (for analytics)
    if not _col_exists("rehab_plans", "phase_blueprint_key"):
        op.add_column("rehab_plans", sa.Column("phase_blueprint_key", sa.String(64), nullable=True))

    # 4. rehab_plans: record generation timeout value for debugging
    if not _col_exists("rehab_plans", "generation_timeout_s"):
        op.add_column("rehab_plans", sa.Column("generation_timeout_s", sa.Integer(), nullable=True, server_default="480"))

    # 5. plan_generation_cache: index created_at for cleanup jobs
    op.create_index(
        "ix_plan_generation_cache_created_at",
        "plan_generation_cache",
        ["created_at"],
        if_not_exists=True,
    )


def downgrade():
    op.drop_index("ix_plan_generation_cache_created_at", "plan_generation_cache", if_exists=True)
    op.drop_index("ix_safe_fallback_library_is_active", "safe_fallback_library", if_exists=True)

    for col in ["generation_timeout_s", "phase_blueprint_key", "is_fallback"]:
        if _col_exists("rehab_plans", col):
            op.drop_column("rehab_plans", col)
