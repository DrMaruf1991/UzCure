"""v717: Merge fix6_monitoring_val and v716_rehab_ddi_impact heads.

Problem: fix6_monitoring_val and v716_rehab_ddi_impact are both heads,
causing 'alembic upgrade head' to fail with 'Multiple head revisions' error.
This blocks backend startup (start.sh fails at migrations).

Root cause: fix6_monitoring_val has down_revision=v800_complete_audit_fixes
while v716_rehab_ddi_impact has down_revision=v715_synergy_effect.
They diverged from different parent commits.

Fix: This no-op merge migration consolidates both heads into a single linear history.
No schema changes — both branches are already applied to the database.

Revision ID: v717_merge_fix6_and_v716
Revises: fix6_monitoring_val, v716_rehab_ddi_impact
Create Date: 2026-03-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "v717_merge_fix6_and_v716"
down_revision: Union[str, Sequence[str]] = ("fix6_monitoring_val", "v716_rehab_ddi_impact")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

