"""v807: merge heads after v804 branch split.

This revision merges the following heads into a single linear head:
- v805_semantic_model_alignment
- v806_medication_schedule

No schema changes are performed.

Revision ID: v807_merge_v805_v806
Revises: v805_semantic_model_alignment, v806_medication_schedule
Create Date: 2026-03-23
"""

# revision identifiers, used by Alembic.
revision = "v807_merge_v805_v806"
down_revision = ("v805_semantic_model_alignment", "v806_medication_schedule")
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Merge-only revision; no schema changes.
    pass


def downgrade() -> None:
    # Merge-only revision; no schema changes.
    pass
