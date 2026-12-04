"""v710: Merge dual heads (3ba8657cdd28 + v709_monitoring_tables).

Problem: v708 (3ba8657cdd28) and v709 both had down_revision=v707_db_consolidation.
This created two Alembic heads, causing 'alembic upgrade head' to fail with
'ERROR: Multiple head revisions are present' — blocking all deployments via start.sh.

Root cause: v709 was added after v708 but with down_revision pointing to v707
instead of v708. Both branches have already been applied to production.

Fix: This no-op merge migration unifies the two heads into a single linear history.
No schema changes — both branches' DDL is already applied.

Revision ID: v710_merge_final_head
Revises: 3ba8657cdd28, v709_monitoring_tables
Create Date: 2026-03-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'v710_merge_final_head'
down_revision: Union[str, None] = ('3ba8657cdd28', 'v709_monitoring_tables')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """No-op: both branches already applied to production."""
    pass


def downgrade() -> None:
    """No-op: merge only."""
    pass
