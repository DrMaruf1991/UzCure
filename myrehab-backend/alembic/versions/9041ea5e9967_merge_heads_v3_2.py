"""merge_heads_v3.2

Revision ID: 9041ea5e9967
Revises: v703_evidence_v3_new_tables, v704_mesh_is_active
Create Date: 2026-03-04 17:45:07.259946

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9041ea5e9967'
down_revision: Union[str, None] = ('v703_evidence_v3_new_tables', 'v704_mesh_is_active')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
