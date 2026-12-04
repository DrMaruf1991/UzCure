"""v993_widen_evidence_level_cebm — fit the appraisal sentinel value.

The appraisal enrichment writes sentinel `evidence_level_cebm="not_classified"`
(13 chars) but the column was String(10), so every enrichment commit failed
(`StringDataRightTruncation`) and tags/appraisal were never persisted (the feed
still rendered, recomputed each request). Widen to 30. Not clinic-scoped.
"""
from alembic import op
import sqlalchemy as sa


revision = "v993_widen_evidence_level_cebm"
down_revision = "v992_journal_feed_trilingual_text"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "doctor_journal_feeds",
        "evidence_level_cebm",
        existing_type=sa.String(length=10),
        type_=sa.String(length=30),
        existing_nullable=True,
    )


def downgrade() -> None:
    # Sentinels written while widened (e.g. "not_classified") exceed 10 chars;
    # null them so the narrow does not fail on existing data.
    op.execute(
        "UPDATE doctor_journal_feeds SET evidence_level_cebm = NULL "
        "WHERE char_length(evidence_level_cebm) > 10"
    )
    op.alter_column(
        "doctor_journal_feeds",
        "evidence_level_cebm",
        existing_type=sa.String(length=30),
        type_=sa.String(length=10),
        existing_nullable=True,
    )
