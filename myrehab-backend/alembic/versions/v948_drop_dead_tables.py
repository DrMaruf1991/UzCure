"""v948: drop dead orphan tables (no readers, no writers, no FK).

Confirmed dead in `docs/db_architecture_review.md` section 3:
  - active_plan_mutex          — replaced by pg_try_advisory_lock
  - plan_generation_cache      — caching disabled in v2
  - safe_fallback_used_log     — fallback removed in v2
  - registry_gap_tracker       — telemetry, no readers
  - system_health_log          — diagnostic, no readers
  - table_changelog            — diagnostic, no readers
  - sync_versions              — diagnostic, no readers
  - equity_metrics             — analytics scaffold, no readers
  - generation_configs         — config moved to env

These tables are dropped destructively. Downgrade re-creates the bare
shell (column types only) for rollback safety; data is not recoverable.

Revision ID: v948_drop_dead_tables
Revises: v947_tenancy_denorm_batch3
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v948_drop_dead_tables"
down_revision = "v947_tenancy_denorm_batch3"
branch_labels = None
depends_on = None


_DEAD_TABLES = (
    "active_plan_mutex",
    "plan_generation_cache",
    "safe_fallback_used_log",
    "registry_gap_tracker",
    "system_health_log",
    "table_changelog",
    "sync_versions",
    "equity_metrics",
    "generation_configs",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    for tbl in _DEAD_TABLES:
        if tbl in existing:
            op.drop_table(tbl)


def downgrade() -> None:
    # Best-effort recreation as bare placeholder so rollback doesn't
    # immediately break anything; original column shape is not restored.
    for tbl in _DEAD_TABLES:
        op.create_table(
            tbl,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("placeholder", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
