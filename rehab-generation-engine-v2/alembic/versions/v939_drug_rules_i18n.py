"""v939: i18n columns for medication_rules + safety_rules.

Adds nullable JSONB columns `text_uz` and `text_ru` so admin-curated
translations can be served without an LLM round-trip in plan_v2 or in the
admin UI. Existing English text remains in the `constraints` / `escalation`
fields; new columns mirror that shape per language.

When set:
  text_uz: [{"text": "...", "type": "warning"}, ...]
  text_ru: [{"text": "...", "type": "warning"}, ...]

When NULL: plan_v2 LLM produces a translation at generation time; admin UI
shows the English fallback with a "translate via LLM" affordance.

Revision ID: v939_drug_rules_i18n
Revises: v938_plan_generation_jobs
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "v939_drug_rules_i18n"
down_revision = "v938_plan_generation_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "medication_rules",
        sa.Column("text_uz", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "medication_rules",
        sa.Column("text_ru", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "safety_rules",
        sa.Column("text_uz", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "safety_rules",
        sa.Column("text_ru", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("safety_rules", "text_ru")
    op.drop_column("safety_rules", "text_uz")
    op.drop_column("medication_rules", "text_ru")
    op.drop_column("medication_rules", "text_uz")
