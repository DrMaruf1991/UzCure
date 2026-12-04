"""v983_board_question_pearl_trilingual — add ru/uz pearl columns.

The board-prep LLM emits `high_yield_pearl` in EN/RU/UZ, but only EN is
persisted. RU/UZ doctors see the English pearl under a localized header —
mismatched UX. Add the two missing columns; future generations populate them.

Existing rows leave `_ru/_uz` NULL; frontend falls back to EN on miss.
"""
from alembic import op
import sqlalchemy as sa


revision = "v983_board_question_pearl_trilingual"
down_revision = "v982_auto_resolve_stale_legacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "doctor_board_questions",
        sa.Column("high_yield_pearl_ru", sa.Text(), nullable=True),
    )
    op.add_column(
        "doctor_board_questions",
        sa.Column("high_yield_pearl_uz", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("doctor_board_questions", "high_yield_pearl_uz")
    op.drop_column("doctor_board_questions", "high_yield_pearl_ru")
