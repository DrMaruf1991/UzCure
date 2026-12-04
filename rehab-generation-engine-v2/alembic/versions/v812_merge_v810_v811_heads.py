"""Merge heads: v810_missing_plan_cols + v811_daily_tasks_guard

Revision ID: v812_merge_v810_v811
Revises: v810_missing_plan_cols, v811_daily_tasks_guard
Create Date: 2026-03-24
"""

from typing import Sequence, Union


revision: str = "v812_merge_v810_v811"
down_revision: Union[str, Sequence[str], None] = (
    "v810_missing_plan_cols",
    "v811_daily_tasks_guard",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
