"""v971_patient_education_cards_trilingual_action_item — trilingual action_item.

Spec §12A requires every patient-facing field to render in the patient's
language. The original `action_item` column held a single English (or
LLM-chosen-language) string. Cards therefore showed English action
instructions even when the rest of the card rendered in UZ/RU. This
migration adds `action_item_ru` and `action_item_uz` so the LLM can
populate all three at generation time and the UI can pick by locale.

Existing rows keep `action_item` as the English fallback; the new
columns are NULL until the generator backfills them on next delivery.
"""
from alembic import op
import sqlalchemy as sa


revision = "v971_patient_education_cards_trilingual_action_item"
down_revision = "v970_rehab_plans_one_current_per_patient_clinic"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "patient_education_cards",
        sa.Column("action_item_ru", sa.Text(), nullable=True),
    )
    op.add_column(
        "patient_education_cards",
        sa.Column("action_item_uz", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("patient_education_cards", "action_item_uz")
    op.drop_column("patient_education_cards", "action_item_ru")
