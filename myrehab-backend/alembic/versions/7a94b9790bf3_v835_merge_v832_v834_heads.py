"""v835_merge_v832_v834_heads

Revision ID: 7a94b9790bf3
Revises: v832_exercise_schema_parity, v834_idx_audit_evidence_ledger
Create Date: 2026-04-11 19:20:48.709247

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7a94b9790bf3'
down_revision: Union[str, None] = ('v832_exercise_schema_parity', 'v834_idx_audit_evidence_ledger')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
