"""v955 — link plan_generation_jobs to rehab_plans on approve

Adds:
  * plan_generation_jobs.plan_id FK -> rehab_plans.id (nullable)
  * plan_generation_jobs.approved_at, approved_by_id, rejected_at,
    rejection_reason, edit_count
  * Status state machine extension: 'approved', 'rejected', 'delivered'
    are stored in the existing `status` varchar column (no enum change).
"""

from alembic import op
import sqlalchemy as sa


revision = "v955_plan_jobs_approval_link"
down_revision = "v954_mdt_teleconsult_tenancy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plan_generation_jobs",
        sa.Column("plan_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "plan_generation_jobs_plan_id_fkey",
        "plan_generation_jobs",
        "rehab_plans",
        ["plan_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_plan_generation_jobs_plan_id",
        "plan_generation_jobs",
        ["plan_id"],
    )

    op.add_column(
        "plan_generation_jobs",
        sa.Column("approved_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "plan_generation_jobs",
        sa.Column("approved_by_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "plan_generation_jobs_approved_by_fkey",
        "plan_generation_jobs",
        "users",
        ["approved_by_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column(
        "plan_generation_jobs",
        sa.Column("rejected_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "plan_generation_jobs",
        sa.Column(
            "rejection_reason", sa.String(length=500), nullable=True
        ),
    )
    op.add_column(
        "plan_generation_jobs",
        sa.Column(
            "edit_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    op.drop_column("plan_generation_jobs", "edit_count")
    op.drop_column("plan_generation_jobs", "rejection_reason")
    op.drop_column("plan_generation_jobs", "rejected_at")
    op.drop_constraint(
        "plan_generation_jobs_approved_by_fkey",
        "plan_generation_jobs",
        type_="foreignkey",
    )
    op.drop_column("plan_generation_jobs", "approved_by_id")
    op.drop_column("plan_generation_jobs", "approved_at")
    op.drop_index(
        "ix_plan_generation_jobs_plan_id",
        table_name="plan_generation_jobs",
    )
    op.drop_constraint(
        "plan_generation_jobs_plan_id_fkey",
        "plan_generation_jobs",
        type_="foreignkey",
    )
    op.drop_column("plan_generation_jobs", "plan_id")
