"""v829_fix_otp_code_column_length

Revision ID: db3fb3000b46
Revises: 14553b8142df
Create Date: 2026-04-03 14:17:53.183918

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'db3fb3000b46'
down_revision: Union[str, None] = '14553b8142df'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Fix OTP code column to accommodate SHA256 hash (64 chars) instead of plain 6-digit code
    # This fixes HIGH-17 security requirement: hash OTP with phone as salt
    op.execute('ALTER TABLE otp_codes ALTER COLUMN code TYPE VARCHAR(64)')


def downgrade() -> None:
    # Revert to original 6-char limit (for plain OTP storage)
    op.execute('ALTER TABLE otp_codes ALTER COLUMN code TYPE VARCHAR(6)')
