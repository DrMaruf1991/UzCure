"""v1072_master_patient_index

Master Patient Index (v7 sections 27 and 76).

Identifiers, match candidates, merge log and aliases. Matching compares hashes,
never decrypted values, so the index can find duplicates without any part of it
holding readable identity.

There is no auto-merge threshold column, and that absence is deliberate: the
schema offers nowhere to configure one.

Revision ID: v1072_master_patient_index
Revises: v1071_terminology_service
"""

import sqlalchemy as sa
from alembic import op

revision = "v1072_master_patient_index"
down_revision = "v1071_terminology_service"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patient_identifiers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("system", sa.String(length=40), nullable=False),
        sa.Column("assigning_authority", sa.String(length=160), nullable=True),
        sa.Column("value_hash", sa.String(length=64), nullable=False),
        sa.Column("encrypted_value", sa.String(length=512), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "system",
            "assigning_authority",
            "value_hash",
            "patient_id",
            name="uq_patient_identifier_value",
        ),
    )
    op.create_index("ix_patient_identifiers_patient_id", "patient_identifiers", ["patient_id"])
    op.create_index("ix_patient_identifiers_system", "patient_identifiers", ["system"])
    op.create_index("ix_patient_identifiers_value_hash", "patient_identifiers", ["value_hash"])
    op.create_index("ix_patient_identifier_lookup", "patient_identifiers", ["system", "value_hash"])

    op.create_table(
        "patient_match_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_a_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patient_b_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("method", sa.String(length=20), nullable=False),
        sa.Column("score", sa.Numeric(5, 4), nullable=False),
        sa.Column("matched_on", sa.JSON(), nullable=False),
        sa.Column("conflicts", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending_review"),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("patient_a_id", "patient_b_id", name="uq_patient_match_pair"),
    )
    op.create_index("ix_patient_match_candidates_a", "patient_match_candidates", ["patient_a_id"])
    op.create_index("ix_patient_match_candidates_b", "patient_match_candidates", ["patient_b_id"])
    op.create_index("ix_patient_match_status", "patient_match_candidates", ["status"])

    op.create_table(
        "patient_merge_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "surviving_patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "merged_patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            sa.Integer(),
            sa.ForeignKey("patient_match_candidates.id"),
            nullable=True,
        ),
        sa.Column("merged_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "merged_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("restore_payload", sa.JSON(), nullable=True),
        sa.Column("unmerged_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("unmerged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unmerge_reason", sa.Text(), nullable=True),
    )
    op.create_index("ix_patient_merge_log_surviving", "patient_merge_log", ["surviving_patient_id"])
    op.create_index("ix_patient_merge_log_merged", "patient_merge_log", ["merged_patient_id"])

    op.create_table(
        "patient_aliases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name_hash", sa.String(length=64), nullable=False),
        sa.Column("encrypted_name", sa.String(length=512), nullable=True),
        sa.Column("source", sa.String(length=60), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("patient_id", "name_hash", name="uq_patient_alias_name"),
    )
    op.create_index("ix_patient_aliases_patient_id", "patient_aliases", ["patient_id"])
    op.create_index("ix_patient_aliases_name_hash", "patient_aliases", ["name_hash"])


def downgrade() -> None:
    op.drop_table("patient_aliases")
    op.drop_table("patient_merge_log")
    op.drop_table("patient_match_candidates")
    op.drop_table("patient_identifiers")
