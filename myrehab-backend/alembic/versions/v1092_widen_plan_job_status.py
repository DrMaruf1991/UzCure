"""Widen plan-generation workflow status for clinician reconciliation.

Revision ID: v1092_widen_plan_job_status
Revises: v1091_clinical_document_provenance

The canonical ``needs_clinician_input`` state is 21 characters.  The original
VARCHAR(20) rejected the terminal UPDATE after a correct fail-closed clinical
assessment, leaving the durable job row stuck in ``running``.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1092_widen_plan_job_status"
down_revision = "v1091_clinical_document_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "plan_generation_jobs",
        "status",
        existing_type=sa.String(length=20),
        type_=sa.String(length=32),
        existing_nullable=False,
    )


def downgrade() -> None:
    # PostgreSQL refuses this downgrade while a 21-character canonical state is
    # present. That fail-closed behavior is preferable to truncating workflow
    # state and corrupting the queue.
    op.alter_column(
        "plan_generation_jobs",
        "status",
        existing_type=sa.String(length=32),
        type_=sa.String(length=20),
        existing_nullable=False,
    )
