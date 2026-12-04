"""backfill_mdt_recording_columns_if_missing

Revision ID: f1c2d3e4a5b6
Revises: e1a2b3c4d5f6
Create Date: 2026-04-17 06:56:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "f1c2d3e4a5b6"
down_revision: Union[str, Sequence[str], None] = "e1a2b3c4d5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Defensive migration for environments where schema was stamped ahead.
    op.execute(
        """
        ALTER TABLE mdt_meetings
        ADD COLUMN IF NOT EXISTS is_recorded BOOLEAN DEFAULT false
        """
    )
    op.execute(
        """
        ALTER TABLE mdt_meetings
        ADD COLUMN IF NOT EXISTS recording_url VARCHAR(500)
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE mdt_meetings DROP COLUMN IF EXISTS recording_url")
    op.execute("ALTER TABLE mdt_meetings DROP COLUMN IF EXISTS is_recorded")

