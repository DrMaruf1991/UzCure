"""Preserve script-specific language tags through every legacy locale column."""
from alembic import op
import sqlalchemy as sa

revision = "v1189_locale_storage"
down_revision = "v1188_submission_deadline"
branch_labels = None
depends_on = None

COLUMNS = (
    ("guideline_packs", "language"),
    ("diagnosis_local_aliases", "language"),
    ("condition_system_map", "language"),
    ("icd10_keyword_map", "language"),
    ("patient_education_cards", "original_language"),
    ("plan_delivery_confirmation", "language_viewed"),
)


def upgrade():
    for table, column in COLUMNS:
        op.alter_column(table, column, existing_type=sa.String(5), type_=sa.String(35))


def downgrade():
    # Never silently truncate an Uzbek script tag or alter its meaning. Check
    # every column before changing any schema so rollback is all-or-nothing.
    bind = op.get_bind()
    for table, column in COLUMNS:
        if bind.execute(sa.text(
            f'SELECT 1 FROM "{table}" WHERE length("{column}") > 5 LIMIT 1'
        )).first() is not None:
            raise RuntimeError(f"Cannot narrow {table}.{column}: script-specific language tags exist")
    for table, column in COLUMNS:
        op.alter_column(table, column, existing_type=sa.String(35), type_=sa.String(5))
