"""Optional encrypted per-dispatch observations; no historical backfill.

Upgrade before starting new workers. Old workers tolerate the nullable column.
Downgrade only after reverting new workers; it removes technical observations,
never request/response artifacts, usage, clinical content or approval records.
"""

from alembic import op
import sqlalchemy as sa

revision = "v1138_provider_observation"
down_revision = "v1137_caregiver_access_notice_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # EncryptedJSON stores ciphertext as BYTEA, not a queryable clinical JSON envelope.
    op.add_column(
        "plan_generation_calls",
        sa.Column("provider_observation_json", sa.LargeBinary(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("plan_generation_calls", "provider_observation_json")
