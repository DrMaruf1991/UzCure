"""merge_v106_tenancy

Revision ID: d75ce81638aa
Revises: v105_phase4_validation, v106_multi_tenancy
Create Date: 2026-02-09 16:06:46.274655

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd75ce81638aa'
down_revision: Union[str, None] = ('v105_phase4_validation', 'v106_multi_tenancy')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
