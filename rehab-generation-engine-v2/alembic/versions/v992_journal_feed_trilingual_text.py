"""v992_journal_feed_trilingual_text — localize journal title + relevance + limitations.

The doctor journal feed already stores summary/bottom_line/quality in en/ru/uz,
but `title`, `relevance_to_doctor`, and `limitations_note` were English-only,
leaking English into UZ/RU plans (list + detail). Add nullable uz/ru variants;
the bare columns stay the English value (fallback). Worker fills the variants
from the LLM on ingestion. Not clinic-scoped — doctor_journal_feeds is
doctor-keyed.
"""
from alembic import op
import sqlalchemy as sa


revision = "v992_journal_feed_trilingual_text"
down_revision = "v991_daily_tasks_clinic_id_not_null"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("doctor_journal_feeds", sa.Column("title_uz", sa.Text(), nullable=True))
    op.add_column("doctor_journal_feeds", sa.Column("title_ru", sa.Text(), nullable=True))
    op.add_column(
        "doctor_journal_feeds",
        sa.Column("relevance_to_doctor_uz", sa.Text(), nullable=True),
    )
    op.add_column(
        "doctor_journal_feeds",
        sa.Column("relevance_to_doctor_ru", sa.Text(), nullable=True),
    )
    op.add_column(
        "doctor_journal_feeds", sa.Column("limitations_note_uz", sa.Text(), nullable=True)
    )
    op.add_column(
        "doctor_journal_feeds", sa.Column("limitations_note_ru", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("doctor_journal_feeds", "limitations_note_ru")
    op.drop_column("doctor_journal_feeds", "limitations_note_uz")
    op.drop_column("doctor_journal_feeds", "relevance_to_doctor_ru")
    op.drop_column("doctor_journal_feeds", "relevance_to_doctor_uz")
    op.drop_column("doctor_journal_feeds", "title_ru")
    op.drop_column("doctor_journal_feeds", "title_uz")
