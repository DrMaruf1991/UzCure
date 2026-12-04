"""v943: FK constraints on plan_generation_jobs.

Initial v938 migration created plan_generation_jobs with bare integer
columns for tenancy + ownership. Adding FK constraints now so orphaned
rows are impossible and CASCADE / SET NULL semantics are enforced.

Revision ID: v943_plan_jobs_fk
Revises: v942_llm_usage_logs_tenancy
Create Date: 2026-05-05
"""
from alembic import op


revision = "v943_plan_jobs_fk"
down_revision = "v942_llm_usage_logs_tenancy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_foreign_key(
        "plan_generation_jobs_clinic_id_fkey",
        "plan_generation_jobs",
        "clinics",
        ["clinic_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "plan_generation_jobs_doctor_id_fkey",
        "plan_generation_jobs",
        "users",
        ["doctor_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "plan_generation_jobs_patient_id_fkey",
        "plan_generation_jobs",
        "patients",
        ["patient_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "plan_generation_jobs_patient_id_fkey",
        "plan_generation_jobs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "plan_generation_jobs_doctor_id_fkey",
        "plan_generation_jobs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "plan_generation_jobs_clinic_id_fkey",
        "plan_generation_jobs",
        type_="foreignkey",
    )
