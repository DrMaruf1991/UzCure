"""v802: merge heads v717 and v801

Revision ID: v802_merge_v717_v801_heads
Revises: v717_merge_fix6_and_v716, v801_doctor_identity_cleanup
Create Date: 2026-03-17
"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "v802_merge_v717_v801_heads"
down_revision = ("v717_merge_fix6_and_v716", "v801_doctor_identity_cleanup")
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Merge-only revision; no schema changes.
    pass


def downgrade() -> None:
    # Merge-only revision; no schema changes.
    pass

