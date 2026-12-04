"""v952: drop unused feature tables (MDT, teleconsult, pilot, empty drug refs).

Confirmed unused / dead in `docs/db_architecture_review.md`. Dropping
recovers schema clarity and removes maintenance load.

Categories:
  Empty drug reference tables (no rows ever in dev):
    drug_therapeutic_ranges, drug_washout_periods,
    food_drug_interactions, pharmacogenomic_rules

  MDT (multi-disciplinary team chat) — feature was scaffolded but never shipped:
    mdt_chat_message_reads, mdt_chat_messages, mdt_notes,
    mdt_meetings, mdt_members, mdt_teams

  Teleconsult — scaffolded, never shipped:
    teleconsult_reminders, teleconsult_sessions, teleconsult_availability

  Pilot studies — research scaffold:
    pilot_study_participants, pilot_studies

Drop order matters: child tables before parents (FK).

Revision ID: v952_drop_unused_features
Revises: v951_encrypt_clinical_phi
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v952_drop_unused_features"
down_revision = "v951_encrypt_clinical_phi"
branch_labels = None
depends_on = None


# Drop order: child first, parent last.
_DROP_ORDER = (
    # MDT chat children
    "mdt_chat_message_reads",
    "mdt_chat_messages",
    "mdt_notes",
    # MDT membership
    "mdt_members",
    "mdt_meetings",
    "mdt_teams",
    # Teleconsult
    "teleconsult_reminders",
    "teleconsult_sessions",
    "teleconsult_availability",
    # Pilot studies
    "pilot_study_participants",
    "pilot_studies",
    # Empty drug reference tables
    "drug_therapeutic_ranges",
    "drug_washout_periods",
    "food_drug_interactions",
    "pharmacogenomic_rules",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    for tbl in _DROP_ORDER:
        if tbl in existing:
            op.drop_table(tbl)


def downgrade() -> None:
    # Recreate as bare placeholders. Original data not recoverable.
    for tbl in reversed(_DROP_ORDER):
        op.create_table(
            tbl,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("placeholder", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
