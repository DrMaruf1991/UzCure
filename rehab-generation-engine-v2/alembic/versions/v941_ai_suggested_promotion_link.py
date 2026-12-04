"""v941: link AI-suggested exercises to registry once promoted.

Admin oracle UI (Stage J) lets the clinical lead approve an
`ai_suggested_exercises` row by copying it into `exercise_library`. This
column records that link so we can later trace registry rows back to their
LLM origin.

Revision ID: v941_ai_suggested_promotion_link
Revises: v940_medication_rules_versioning
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v941_ai_suggested_promotion_link"
down_revision = "v940_medication_rules_versioning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_suggested_exercises",
        sa.Column("promoted_to_exercise_id", sa.String(length=100), nullable=True),
    )
    op.create_foreign_key(
        "ai_suggested_exercises_promoted_fkey",
        "ai_suggested_exercises",
        "exercise_library",
        ["promoted_to_exercise_id"],
        ["exercise_id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_ai_suggested_promoted",
        "ai_suggested_exercises",
        ["promoted_to_exercise_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_ai_suggested_promoted", table_name="ai_suggested_exercises")
    op.drop_constraint(
        "ai_suggested_exercises_promoted_fkey",
        "ai_suggested_exercises",
        type_="foreignkey",
    )
    op.drop_column("ai_suggested_exercises", "promoted_to_exercise_id")
