"""v961: mdt_case_conferences — 7 tables for MDT case conference coordination.

Adds the case conference subsystem (second opinion, cross-clinic access, audit).
Complements the legacy mdt_teams / mdt_meetings tables from v081_mdt_collaboration.

Tables created (in dependency order):
  1. mdt_case_conferences      — the session itself
  2. mdt_case_participants     — who's attending
  3. mdt_case_invitations      — invitation status / channel
  4. mdt_case_access_requests  — cross-clinic data access requests
  5. mdt_case_decisions        — decisions made + linked rehab plan
  6. mdt_case_messages         — in-session chat
  7. mdt_case_audit_events     — audit trail across the whole subsystem

Net-new tables — none of these exist in v960 or earlier. Models live at
`app/models/mdt_coordination.py`.

Revision ID: v961_mdt_case_conferences
Revises: v960_doctor_reward_ledger
Create Date: 2026-05-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v996_mdt_case_conferences"
down_revision = "v995_doctor_reward_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- 1. mdt_case_conferences (parent of others via session_id) ----
    op.create_table(
        "mdt_case_conferences",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id"),
            nullable=False,
        ),
        sa.Column(
            "team_id",
            sa.Integer(),
            sa.ForeignKey("mdt_teams.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "mdt_meeting_id",
            sa.Integer(),
            sa.ForeignKey("mdt_meetings.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "requesting_doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column(
            "owning_doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("source_scope", sa.String(length=40), nullable=False, server_default=sa.text("'assigned'")),
        sa.Column("conference_type", sa.String(length=80), nullable=False),
        sa.Column("urgency", sa.String(length=40), nullable=False, server_default=sa.text("'routine'")),
        sa.Column("status", sa.String(length=60), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tz", sa.String(length=64), nullable=True, server_default=sa.text("'Asia/Tashkent'")),
        sa.Column("question", sa.Text(), nullable=True),
        sa.Column("reason_referral", sa.Text(), nullable=True),
        sa.Column("requested_specialties", sa.JSON(), nullable=True),
        sa.Column("privacy_level", sa.String(length=40), nullable=True, server_default=sa.text("'full_case'")),
        sa.Column("include_documents", sa.JSON(), nullable=True),
        sa.Column("case_packet_json", sa.JSON(), nullable=True),
        sa.Column("meeting_format", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_mdt_case_conferences_patient", "mdt_case_conferences", ["patient_id"])
    op.create_index("ix_mdt_case_conferences_clinic", "mdt_case_conferences", ["clinic_id"])
    op.create_index("ix_mdt_case_conferences_status", "mdt_case_conferences", ["status"])
    op.create_index(
        "ix_mdt_case_conferences_scheduled_start",
        "mdt_case_conferences",
        ["scheduled_start"],
    )
    op.create_index("ix_mdt_case_conferences_team_id", "mdt_case_conferences", ["team_id"])
    op.create_index("ix_mdt_case_conferences_mdt_meeting_id", "mdt_case_conferences", ["mdt_meeting_id"])
    op.create_index(
        "ix_mdt_case_conferences_requesting_doctor_id",
        "mdt_case_conferences",
        ["requesting_doctor_id"],
    )
    op.create_index(
        "ix_mdt_case_conferences_owning_doctor_id",
        "mdt_case_conferences",
        ["owning_doctor_id"],
    )

    # ---- 2. mdt_case_participants ----
    op.create_table(
        "mdt_case_participants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=60), nullable=True),
        sa.Column("specialty", sa.String(length=120), nullable=True),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=True),
        sa.Column("invitation_status", sa.String(length=40), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_mdt_case_participants_session_id", "mdt_case_participants", ["session_id"])
    op.create_index("ix_mdt_case_participants_user_id", "mdt_case_participants", ["user_id"])
    op.create_index("ix_mdt_case_participants_clinic_id", "mdt_case_participants", ["clinic_id"])

    # ---- 3. mdt_case_invitations ----
    op.create_table(
        "mdt_case_invitations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "invited_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("invited_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default=sa.text("'invited'")),
        sa.Column("channel", sa.String(length=40), nullable=True, server_default=sa.text("'in_app'")),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decline_reason", sa.Text(), nullable=True),
        sa.Column(
            "delegated_to_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
    )
    op.create_index("ix_mdt_case_invitations_session_id", "mdt_case_invitations", ["session_id"])
    op.create_index(
        "ix_mdt_case_invitations_invited_user_id",
        "mdt_case_invitations",
        ["invited_user_id"],
    )
    op.create_index("ix_mdt_case_invitations_status", "mdt_case_invitations", ["status"])
    op.create_index(
        "ix_mdt_case_inv_session_user",
        "mdt_case_invitations",
        ["session_id", "invited_user_id"],
    )

    # ---- 4. mdt_case_access_requests ----
    op.create_table(
        "mdt_case_access_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "requesting_doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column(
            "requesting_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id"),
            nullable=False,
        ),
        sa.Column(
            "owning_doctor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "owning_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id"),
            nullable=False,
        ),
        sa.Column("requested_scope", sa.String(length=40), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=40),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("approved_scope", sa.String(length=40), nullable=True),
        sa.Column("approved_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_patient_identifier", sa.String(length=120), nullable=True),
        sa.Column("remote_clinic_label", sa.String(length=255), nullable=True),
        sa.Column("region", sa.String(length=120), nullable=True),
        sa.Column("clinical_question", sa.Text(), nullable=True),
        sa.Column("requested_specialty", sa.String(length=120), nullable=True),
        sa.Column("urgency", sa.String(length=40), nullable=True),
        sa.Column("proposed_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("privacy_level", sa.String(length=40), nullable=True),
        sa.Column(
            "resolved_patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approval_note", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_mdt_case_access_requests_patient_id",
        "mdt_case_access_requests",
        ["patient_id"],
    )
    op.create_index(
        "ix_mdt_case_access_requests_requesting_doctor_id",
        "mdt_case_access_requests",
        ["requesting_doctor_id"],
    )
    op.create_index(
        "ix_mdt_case_access_requests_owning_doctor_id",
        "mdt_case_access_requests",
        ["owning_doctor_id"],
    )
    op.create_index(
        "ix_mdt_case_access_requests_status",
        "mdt_case_access_requests",
        ["status"],
    )
    op.create_index(
        "ix_mdt_case_access_requests_resolved_patient_id",
        "mdt_case_access_requests",
        ["resolved_patient_id"],
    )
    op.create_index(
        "ix_mdt_access_patient_status",
        "mdt_case_access_requests",
        ["patient_id", "status"],
    )

    # ---- 5. mdt_case_decisions ----
    op.create_table(
        "mdt_case_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("decision_type", sa.String(length=80), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.String(length=40),
            nullable=False,
            server_default=sa.text("'open'"),
        ),
        sa.Column(
            "linked_plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("linked_patient_action_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mdt_case_decisions_session_id", "mdt_case_decisions", ["session_id"])

    # ---- 6. mdt_case_messages ----
    op.create_table(
        "mdt_case_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "sender_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("attachment_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mdt_case_messages_session_id", "mdt_case_messages", ["session_id"])
    op.create_index("ix_mdt_case_messages_sender_id", "mdt_case_messages", ["sender_id"])
    op.create_index("ix_mdt_case_messages_created_at", "mdt_case_messages", ["created_at"])

    # ---- 7. mdt_case_audit_events ----
    op.create_table(
        "mdt_case_audit_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "actor_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mdt_case_audit_events_session_id", "mdt_case_audit_events", ["session_id"])
    op.create_index("ix_mdt_case_audit_events_patient_id", "mdt_case_audit_events", ["patient_id"])
    op.create_index("ix_mdt_case_audit_events_actor_id", "mdt_case_audit_events", ["actor_id"])
    op.create_index("ix_mdt_case_audit_events_event_type", "mdt_case_audit_events", ["event_type"])
    op.create_index("ix_mdt_case_audit_events_created_at", "mdt_case_audit_events", ["created_at"])


def downgrade() -> None:
    # Drop in reverse order — children before parents.
    op.drop_table("mdt_case_audit_events")
    op.drop_table("mdt_case_messages")
    op.drop_table("mdt_case_decisions")
    op.drop_table("mdt_case_access_requests")
    op.drop_table("mdt_case_invitations")
    op.drop_table("mdt_case_participants")
    op.drop_table("mdt_case_conferences")
