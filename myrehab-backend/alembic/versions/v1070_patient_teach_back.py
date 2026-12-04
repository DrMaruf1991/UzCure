"""v1070_patient_teach_back

Teach-back comprehension checks on high-impact instructions (v7 section 27).

The unique constraint on (patient_id, reference_type, reference_id) is the
mechanism that keeps this from becoming an exam: the same instruction can only
ever carry one check, so a scheduler that re-runs cannot accumulate questions
against a patient.

Revision ID: v1070_patient_teach_back
Revises: v1069_notification_patient_id_backfill
"""

import sqlalchemy as sa
from alembic import op

revision = "v1070_patient_teach_back"
down_revision = "v1069_notification_patient_id_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patient_teach_back",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("topic", sa.String(length=32), nullable=False),
        sa.Column("reference_type", sa.String(length=40), nullable=False),
        sa.Column("reference_id", sa.Integer(), nullable=True),
        sa.Column("question_key", sa.String(length=80), nullable=False),
        sa.Column("question_params", sa.JSON(), nullable=True),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("correct_option", sa.String(length=40), nullable=False),
        sa.Column("explanation_key", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_option", sa.String(length=40), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("care_team_signalled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "patient_id",
            "reference_type",
            "reference_id",
            name="uq_teach_back_patient_reference",
        ),
    )
    op.create_index("ix_patient_teach_back_patient_id", "patient_teach_back", ["patient_id"])
    op.create_index("ix_patient_teach_back_clinic_id", "patient_teach_back", ["clinic_id"])
    op.create_index("ix_patient_teach_back_topic", "patient_teach_back", ["topic"])
    op.create_index("ix_patient_teach_back_status", "patient_teach_back", ["status"])
    op.create_index("ix_teach_back_patient_status", "patient_teach_back", ["patient_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_teach_back_patient_status", table_name="patient_teach_back")
    op.drop_index("ix_patient_teach_back_status", table_name="patient_teach_back")
    op.drop_index("ix_patient_teach_back_topic", table_name="patient_teach_back")
    op.drop_index("ix_patient_teach_back_clinic_id", table_name="patient_teach_back")
    op.drop_index("ix_patient_teach_back_patient_id", table_name="patient_teach_back")
    op.drop_table("patient_teach_back")
