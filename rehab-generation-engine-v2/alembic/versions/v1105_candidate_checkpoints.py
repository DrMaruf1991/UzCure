"""Encrypted, request-bound recovery checkpoints for candidate generation."""

from alembic import op
import sqlalchemy as sa

revision = "v1105_candidate_checkpoints"
down_revision = "v1104_caregiver_labs_permission"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plan_generation_jobs",
        sa.Column("candidate_checkpoint_json", sa.LargeBinary(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("plan_generation_jobs", "candidate_checkpoint_json")
