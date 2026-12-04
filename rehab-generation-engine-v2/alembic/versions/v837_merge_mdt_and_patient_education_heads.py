"""v837: merge the mdt_meeting and patient_education_progress heads.

Revision ID: v837_merge_heads
Revises: a1b2c3d4e5f7, v836_mdt_meeting_invites
Create Date: 2026-04-18

Before this commit the graph had two live heads that never got tied
back together:

  - a1b2c3d4e5f7 (create_patient_education_progress_table)
  - v836_mdt_meeting_invites (added duration + invitee columns)

``alembic upgrade head`` fails loudly with multiple heads, so any
fresh deploy would refuse to run migrations until this merge landed.
No-op upgrade/downgrade — the schema work is in the parent revisions;
this file exists purely to unify the graph.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'v837_merge_heads'
down_revision: Union[str, None] = ('a1b2c3d4e5f7', 'v836_mdt_meeting_invites')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
