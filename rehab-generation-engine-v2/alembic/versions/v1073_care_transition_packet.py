"""v1073_care_transition_packet

Structured care-transition packet (v7 sections 27 and 76).

Versions are rows: a sent packet is never edited, because the receiver may
already have acted on it. `section_states` is deliberately unencrypted while
`content` is not -- the receiving system must be able to warn about gaps, and
"we do not know this patient's restrictions" carries no clinical detail of its
own.

There is no clinic_id column, and that absence is the point: a handover crosses
an organisational boundary, so a single-tenant policy would hide it from the one
party who must read it. Sender and receiver are named explicitly, the same shape
cross_clinic_access uses.

Revision ID: v1073_care_transition_packet
Revises: v1072_master_patient_index
"""

import sqlalchemy as sa
from alembic import op

revision = "v1073_care_transition_packet"
down_revision = "v1072_master_patient_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "care_transition_packets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "sender_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "sender_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "receiver_org_id",
            sa.Integer(),
            sa.ForeignKey("care_organizations.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "receiver_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("transition_type", sa.String(length=40), nullable=False),
        sa.Column("root_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "supersedes_id",
            sa.Integer(),
            sa.ForeignKey("care_transition_packets.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("section_states", sa.JSON(), nullable=False),
        sa.Column("unresolved_conflicts", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "acknowledged_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True
        ),
        sa.Column("acknowledgement_note", sa.Text(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "receiver_org_id IS NOT NULL OR receiver_clinic_id IS NOT NULL",
            name="ck_care_transition_has_receiver",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'sent', 'acknowledged', 'cancelled', 'superseded')",
            name="ck_care_transition_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_care_transition_version"),
        sa.UniqueConstraint("root_id", "version", name="uq_care_transition_version"),
    )
    op.create_index(
        "ix_care_transition_packets_patient_id", "care_transition_packets", ["patient_id"]
    )
    op.create_index(
        "ix_care_transition_packets_sender_clinic_id",
        "care_transition_packets",
        ["sender_clinic_id"],
    )
    op.create_index(
        "ix_care_transition_packets_sender_user_id", "care_transition_packets", ["sender_user_id"]
    )
    op.create_index(
        "ix_care_transition_packets_receiver_org_id", "care_transition_packets", ["receiver_org_id"]
    )
    op.create_index(
        "ix_care_transition_packets_receiver_clinic_id",
        "care_transition_packets",
        ["receiver_clinic_id"],
    )
    op.create_index(
        "ix_care_transition_packets_transition_type", "care_transition_packets", ["transition_type"]
    )
    op.create_index("ix_care_transition_packets_root_id", "care_transition_packets", ["root_id"])
    op.create_index("ix_care_transition_packets_status", "care_transition_packets", ["status"])
    op.create_index(
        "ix_care_transition_receiver_org", "care_transition_packets", ["receiver_org_id", "status"]
    )
    op.create_index(
        "ix_care_transition_patient", "care_transition_packets", ["patient_id", "status"]
    )


def downgrade() -> None:
    op.drop_table("care_transition_packets")
