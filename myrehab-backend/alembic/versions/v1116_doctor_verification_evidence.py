"""v1116 — verification records the evidence it was based on.

Approving a doctor now requires a license number; rejecting requires a note.
Both land here so a later audit can see what the verifier actually checked,
not just that they clicked approve.
"""
from alembic import op
import sqlalchemy as sa

revision = "v1116_doctor_verification_evidence"
down_revision = "v1115_user_temporary_password"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("doctors", sa.Column("license_number", sa.String(64), nullable=True))
    op.add_column("doctors", sa.Column("license_expires_at", sa.Date(), nullable=True))
    op.add_column("doctors", sa.Column("verification_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("doctors", "verification_note")
    op.drop_column("doctors", "license_expires_at")
    op.drop_column("doctors", "license_number")
