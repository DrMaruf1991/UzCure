"""v928: Add remaining doctor education v4 columns for schema parity

Fixes runtime 503s where ORM selects columns that are missing in DB:
- doctor_board_questions.slot_label (and related v4 metadata)
- doctor_journal_feeds.quality_narrative_* and other v4 fields

Revision ID: v928_doctor_education_v4_cols
Revises: v927_merge_heads
Create Date: 2026-04-27
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "v928_doctor_education_v4_cols"
down_revision = "v927_merge_heads"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = inspect(bind)
    return column in {c["name"] for c in insp.get_columns(table)}


def _add_if_missing(table: str, column: sa.Column) -> None:
    if not _column_exists(table, column.name):
        op.add_column(table, column)


def _drop_if_exists(table: str, column: str) -> None:
    if _column_exists(table, column):
        op.drop_column(table, column)


def upgrade() -> None:
    # doctor_board_questions (v4 generation metadata)
    _add_if_missing("doctor_board_questions", sa.Column("slot_label", sa.String(length=30), nullable=True))
    _add_if_missing("doctor_board_questions", sa.Column("question_hash", sa.String(length=32), nullable=True))
    _add_if_missing("doctor_board_questions", sa.Column("reference", sa.Text(), nullable=True))
    _add_if_missing("doctor_board_questions", sa.Column("high_yield_pearl", sa.Text(), nullable=True))
    _add_if_missing("doctor_board_questions", sa.Column("domain", sa.String(length=100), nullable=True))
    _add_if_missing("doctor_board_questions", sa.Column("topic_tags", sa.JSON(), nullable=True))

    # doctor_journal_feeds (v4 appraisal/retraction/formulary/ui fields)
    _add_if_missing("doctor_journal_feeds", sa.Column("quality_narrative_en", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("quality_narrative_ru", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("quality_narrative_uz", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("evidence_level_cebm", sa.String(length=10), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("amstar2_proxy", sa.String(length=20), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("agree2_proxy", sa.String(length=20), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("coi_flag", sa.Boolean(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("registered", sa.Boolean(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("registration_id", sa.String(length=20), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("outcome_switching_flag", sa.Boolean(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("multicenter", sa.Boolean(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("follow_up_months", sa.Float(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("endpoint_type", sa.String(length=30), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("harms_reported", sa.Boolean(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("eoc_note", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("correction_doi", sa.String(length=200), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("correction_note", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("retraction_reason", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("retraction_date", sa.String(length=30), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("availability_data", sa.JSON(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("tag", sa.String(length=20), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("relevance_to_doctor", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("patient_impact", sa.JSON(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("limitations_note", sa.Text(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("read_time_minutes", sa.Integer(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("open_access", sa.Boolean(), nullable=True))
    _add_if_missing("doctor_journal_feeds", sa.Column("slot_label", sa.String(length=30), nullable=True))


def downgrade() -> None:
    # Reverse in roughly opposite order
    _drop_if_exists("doctor_journal_feeds", "slot_label")
    _drop_if_exists("doctor_journal_feeds", "open_access")
    _drop_if_exists("doctor_journal_feeds", "read_time_minutes")
    _drop_if_exists("doctor_journal_feeds", "limitations_note")
    _drop_if_exists("doctor_journal_feeds", "patient_impact")
    _drop_if_exists("doctor_journal_feeds", "relevance_to_doctor")
    _drop_if_exists("doctor_journal_feeds", "tag")
    _drop_if_exists("doctor_journal_feeds", "availability_data")
    _drop_if_exists("doctor_journal_feeds", "retraction_date")
    _drop_if_exists("doctor_journal_feeds", "retraction_reason")
    _drop_if_exists("doctor_journal_feeds", "correction_note")
    _drop_if_exists("doctor_journal_feeds", "correction_doi")
    _drop_if_exists("doctor_journal_feeds", "eoc_note")
    _drop_if_exists("doctor_journal_feeds", "harms_reported")
    _drop_if_exists("doctor_journal_feeds", "endpoint_type")
    _drop_if_exists("doctor_journal_feeds", "follow_up_months")
    _drop_if_exists("doctor_journal_feeds", "multicenter")
    _drop_if_exists("doctor_journal_feeds", "outcome_switching_flag")
    _drop_if_exists("doctor_journal_feeds", "registration_id")
    _drop_if_exists("doctor_journal_feeds", "registered")
    _drop_if_exists("doctor_journal_feeds", "coi_flag")
    _drop_if_exists("doctor_journal_feeds", "agree2_proxy")
    _drop_if_exists("doctor_journal_feeds", "amstar2_proxy")
    _drop_if_exists("doctor_journal_feeds", "evidence_level_cebm")
    _drop_if_exists("doctor_journal_feeds", "quality_narrative_uz")
    _drop_if_exists("doctor_journal_feeds", "quality_narrative_ru")
    _drop_if_exists("doctor_journal_feeds", "quality_narrative_en")

    _drop_if_exists("doctor_board_questions", "topic_tags")
    _drop_if_exists("doctor_board_questions", "domain")
    _drop_if_exists("doctor_board_questions", "high_yield_pearl")
    _drop_if_exists("doctor_board_questions", "reference")
    _drop_if_exists("doctor_board_questions", "question_hash")
    _drop_if_exists("doctor_board_questions", "slot_label")

