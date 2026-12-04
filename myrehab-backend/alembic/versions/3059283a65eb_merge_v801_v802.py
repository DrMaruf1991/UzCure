"""merge_v801_v802

Revision ID: 3059283a65eb
Revises: v801_missing_tables, v802_merge_v717_v801_heads
Create Date: 2026-03-18 10:36:47.596814

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3059283a65eb'
down_revision: Union[str, None] = ('v801_missing_tables', 'v802_merge_v717_v801_heads')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
