"""v960: doctor_reward_ledger — subscription-based reward audit trail.

Adds the doctor_reward_ledger table for backend-authoritative idempotent
reward calculation per doctor/patient/subscription-period. Each row represents
one calculation event (payment, refund, exclusion) and is keyed by a unique
idempotency_key to support replay-safe reward computation.

Net-new table — does not exist in v959 or earlier. Model lives at
`app/models/doctor_reward_ledger.py` (DoctorRewardLedger).

Revision ID: v960_doctor_reward_ledger
Revises: v959_drug_rules_review_hotfix
Create Date: 2026-05-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v995_doctor_reward_ledger"
down_revision = "v994_notification_patient_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "doctor_reward_ledger",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id"),
            nullable=False,
        ),
        # Nullable: audit-only excluded rows (e.g. enterprise plan) may have no assigned doctor.
        sa.Column(
            "doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id"),
            nullable=False,
        ),
        sa.Column("subscription_id", sa.Integer(), nullable=True),
        sa.Column("subscription_reference", sa.String(length=120), nullable=True),
        sa.Column("subscription_member_id", sa.String(length=64), nullable=True),
        sa.Column("subscription_period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("subscription_period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "gross_subscription_amount",
            sa.Numeric(precision=18, scale=2),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "net_eligible_subscription_revenue",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column(
            "allocated_patient_revenue",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column(
            "currency",
            sa.String(length=8),
            nullable=False,
            server_default=sa.text("'UZS'"),
        ),
        sa.Column(
            "reward_rate",
            sa.Numeric(precision=8, scale=6),
            nullable=False,
            server_default=sa.text("0.33"),
        ),
        sa.Column(
            "calculated_reward_amount",
            sa.Numeric(precision=18, scale=2),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("points_awarded", sa.Integer(), nullable=True),
        sa.Column(
            "plan_type",
            sa.String(length=40),
            nullable=False,
            server_default=sa.text("'individual'"),
        ),
        sa.Column(
            "event_type",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'payment'"),
        ),
        sa.Column(
            "eligibility_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column(
            "compliance_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column(
            "payout_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("excluded_reason", sa.String(length=255), nullable=True),
        sa.Column("calculation_basis", sa.String(length=120), nullable=True),
        sa.Column("calculation_reason", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=768), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_doctor_reward_ledger_idempotency"),
    )
    op.create_index(
        "ix_doctor_reward_ledger_clinic_id",
        "doctor_reward_ledger",
        ["clinic_id"],
    )
    op.create_index(
        "ix_doctor_reward_ledger_doctor_id",
        "doctor_reward_ledger",
        ["doctor_id"],
    )
    op.create_index(
        "ix_doctor_reward_ledger_patient_id_col",
        "doctor_reward_ledger",
        ["patient_id"],
    )
    op.create_index(
        "ix_doctor_reward_ledger_doctor_clinic",
        "doctor_reward_ledger",
        ["doctor_id", "clinic_id"],
    )
    op.create_index(
        "ix_doctor_reward_ledger_patient",
        "doctor_reward_ledger",
        ["patient_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_doctor_reward_ledger_patient", table_name="doctor_reward_ledger")
    op.drop_index("ix_doctor_reward_ledger_doctor_clinic", table_name="doctor_reward_ledger")
    op.drop_index("ix_doctor_reward_ledger_patient_id_col", table_name="doctor_reward_ledger")
    op.drop_index("ix_doctor_reward_ledger_doctor_id", table_name="doctor_reward_ledger")
    op.drop_index("ix_doctor_reward_ledger_clinic_id", table_name="doctor_reward_ledger")
    op.drop_table("doctor_reward_ledger")
