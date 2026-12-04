"""Preserve original medication timing and explicit clinician configuration."""
from alembic import op
import sqlalchemy as sa

revision = "v1110_medication_schedule_source"
down_revision = "v1109_usage_physical_identity"
branch_labels = None
depends_on = None


def upgrade():
    # Match EncryptedJSON.impl exactly: ciphertext is bytes, never TEXT/JSON.
    op.add_column("patient_medications", sa.Column("schedule_source_json", sa.LargeBinary(), nullable=True))


def downgrade():
    op.drop_column("patient_medications", "schedule_source_json")
