"""v922: Merge all heads into a single linear migration chain.

This is a no-op merge revision that unifies the following independent heads
into one Alembic head so that fresh installs and CI checks have a single
upgrade target:

- v098_med11_audit_logs
- v700_catchup_32_tables
- v810_missing_plan_cols
- v811_daily_tasks_guard
- v921_drop_hardcoded_determin

Revision ID: v922_merge_all_heads
Revises: v098_med11_audit_logs, v700_catchup_32_tables, v810_missing_plan_cols,
         v811_daily_tasks_guard, v921_drop_hardcoded_determin
Create Date: 2026-04-22
"""

from __future__ import annotations

from typing import Union

revision: str = "v922_merge_all_heads"
down_revision: Union[str, tuple[str, ...], None] = (
    "v098_med11_audit_logs",
    "v700_catchup_32_tables",
    "v810_missing_plan_cols",
    "v811_daily_tasks_guard",
    "v921_drop_hardcoded_determin",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Merge revision: intentionally no-op.
    pass


def downgrade() -> None:
    # Merge revision: downgrade is also a no-op.
    pass
