"""MDT structured recommendations, consensus, actions, and plan-change proposals.

Revision ID: v1087_mdt_structured_outcomes
Revises: v1086_fix_pre_edit_plan_column_type
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1087_mdt_structured_outcomes"
down_revision = "v1086_fix_pre_edit_plan_column_type"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mdt_case_recommendations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("author_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("author_role", sa.String(length=120), nullable=True),
        sa.Column("specialty", sa.String(length=120), nullable=True),
        sa.Column("organization_label", sa.String(length=255), nullable=True),
        sa.Column("assessment", sa.Text(), nullable=False),
        sa.Column("recommendation", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("evidence_json", sa.JSON(), nullable=True),
        sa.Column("contraindications", sa.Text(), nullable=True),
        sa.Column("confidence", sa.String(length=40), nullable=True),
        sa.Column(
            "rehab_plan_modification_suggested",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'no'"),
        ),
        sa.Column("follow_up", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default=sa.text("'active'")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
    )
    op.add_column("mdt_case_invitations", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("mdt_case_invitations", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("mdt_case_invitations", sa.Column("revoked_by_user_id", sa.Integer(), nullable=True))
    op.create_index(op.f("ix_mdt_case_invitations_expires_at"), "mdt_case_invitations", ["expires_at"], unique=False)
    op.create_foreign_key(
        op.f("fk_mdt_case_invitations_revoked_by_user_id_users"),
        "mdt_case_invitations",
        "users",
        ["revoked_by_user_id"],
        ["id"],
    )
    op.create_index("ix_mdt_case_recommendations_session", "mdt_case_recommendations", ["session_id", "created_at"])
    op.create_index("ix_mdt_case_recommendations_author", "mdt_case_recommendations", ["author_user_id"])
    op.create_index("ix_mdt_case_recommendations_status", "mdt_case_recommendations", ["status"])

    op.create_table(
        "mdt_decision_participants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "decision_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("stance", sa.String(length=40), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mdt_decision_participants_decision_id", "mdt_decision_participants", ["decision_id"])
    op.create_index("ix_mdt_decision_participants_user_id", "mdt_decision_participants", ["user_id"])
    op.create_index(
        "ix_mdt_decision_participant_unique",
        "mdt_decision_participants",
        ["decision_id", "user_id"],
        unique=True,
    )

    op.create_table(
        "mdt_action_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "decision_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default=sa.text("'open'")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mdt_action_items_session_id", "mdt_action_items", ["session_id"])
    op.create_index("ix_mdt_action_items_decision_id", "mdt_action_items", ["decision_id"])
    op.create_index("ix_mdt_action_items_owner_user_id", "mdt_action_items", ["owner_user_id"])
    op.create_index("ix_mdt_action_session_status", "mdt_action_items", ["session_id", "status"])

    op.create_table(
        "mdt_plan_change_proposals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "decision_id",
            sa.Integer(),
            sa.ForeignKey("mdt_case_decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("current_plan_id", sa.Integer(), sa.ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("proposed_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("impact_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("clinical_reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default=sa.text("'pending_approval'")),
        sa.Column("approved_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("rejected_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("resulting_plan_id", sa.Integer(), sa.ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_mdt_plan_change_proposals_session_id", "mdt_plan_change_proposals", ["session_id"])
    op.create_index("ix_mdt_plan_change_proposals_decision_id", "mdt_plan_change_proposals", ["decision_id"])
    op.create_index("ix_mdt_plan_change_proposals_patient_id", "mdt_plan_change_proposals", ["patient_id"])
    op.create_index("ix_mdt_plan_change_proposals_proposed_by_user_id", "mdt_plan_change_proposals", ["proposed_by_user_id"])
    op.create_index("ix_mdt_plan_change_session_status", "mdt_plan_change_proposals", ["session_id", "status"])


def downgrade() -> None:
    op.drop_table("mdt_plan_change_proposals")
    op.drop_table("mdt_action_items")
    op.drop_table("mdt_decision_participants")
    op.drop_constraint(op.f("fk_mdt_case_invitations_revoked_by_user_id_users"), "mdt_case_invitations", type_="foreignkey")
    op.drop_index(op.f("ix_mdt_case_invitations_expires_at"), table_name="mdt_case_invitations")
    op.drop_column("mdt_case_invitations", "revoked_by_user_id")
    op.drop_column("mdt_case_invitations", "revoked_at")
    op.drop_column("mdt_case_invitations", "expires_at")
    op.drop_table("mdt_case_recommendations")
