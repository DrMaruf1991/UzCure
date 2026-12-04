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
    # The two columns belong to 38a4091d52aa, a sibling branch every database
    # also runs (merged at v837); this revision only made sure they exist. Dropping
    # them here made 38a4091d52aa's own downgrade fail on the missing column and
    # stopped `alembic downgrade base` (E5 downgrade chain).
    pass

