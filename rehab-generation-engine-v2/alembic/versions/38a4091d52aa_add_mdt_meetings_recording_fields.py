"""add_mdt_meetings_recording_fields

Revision ID: 38a4091d52aa
Revises: 7a94b9790bf3
Create Date: 2026-04-15 19:36:48.081958

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '38a4091d52aa'
down_revision: Union[str, None] = '7a94b9790bf3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('mdt_meetings', sa.Column('is_recorded', sa.Boolean(), server_default='false', nullable=True))
    op.add_column('mdt_meetings', sa.Column('recording_url', sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column('mdt_meetings', 'recording_url')
    op.drop_column('mdt_meetings', 'is_recorded')
