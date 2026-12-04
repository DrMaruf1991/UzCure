"""v926: Add missing columns to doctor education tables

Fixes 503 errors on /api/doctor/education/journal-feed and
/api/doctor/education/board-questions caused by ORM models referencing
columns that were never migrated to the DB.

  doctor_journal_feeds.appraisal_signals  — JSON, nullable
  doctor_board_questions.generation_reason — VARCHAR(50), nullable

Revision ID: v926_edu_columns
Revises: v925
Create Date: 2026-04-27
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = 'v926_edu_columns'
down_revision = 'v925'
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = inspect(bind)
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade():
    if not _column_exists("doctor_journal_feeds", "appraisal_signals"):
        op.add_column(
            "doctor_journal_feeds",
            sa.Column("appraisal_signals", sa.JSON(), nullable=True),
        )

    if not _column_exists("doctor_board_questions", "generation_reason"):
        op.add_column(
            "doctor_board_questions",
            sa.Column("generation_reason", sa.String(50), nullable=True),
        )


def downgrade():
    if _column_exists("doctor_board_questions", "generation_reason"):
        op.drop_column("doctor_board_questions", "generation_reason")

    if _column_exists("doctor_journal_feeds", "appraisal_signals"):
        op.drop_column("doctor_journal_feeds", "appraisal_signals")
