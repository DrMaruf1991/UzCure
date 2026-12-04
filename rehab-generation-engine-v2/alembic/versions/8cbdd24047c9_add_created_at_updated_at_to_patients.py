"""Add created_at updated_at to patients

Revision ID: 8cbdd24047c9
Revises: 50b760c6da07
Create Date: 2026-01-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8cbdd24047c9'
down_revision: Union[str, None] = '50b760c6da07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return column_name in {c["name"] for c in _inspector().get_columns(table_name)}


def upgrade() -> None:
    # Add created_at and updated_at to patients table if not exists
    if not _has_column('patients', 'created_at'):
        op.add_column('patients', sa.Column('created_at', sa.DateTime(), server_default=sa.text('NOW()'), nullable=True))
    if not _has_column('patients', 'updated_at'):
        op.add_column('patients', sa.Column('updated_at', sa.DateTime(), server_default=sa.text('NOW()'), nullable=True))


def downgrade() -> None:
    if _has_column('patients', 'updated_at'):
        op.drop_column('patients', 'updated_at')
    if _has_column('patients', 'created_at'):
        op.drop_column('patients', 'created_at')
